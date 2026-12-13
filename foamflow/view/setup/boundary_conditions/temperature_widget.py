#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio

import qasync
from PySide6.QtWidgets import QWidget

from foamflow_core.pfloat import PFloat
from widgets.enum_button_group import EnumButtonGroup
from widgets.simple_sheet_dialog import SimpleSheetDialog

from foamflow.base.base import SpatialScalarList, TemporalScalarList
from foamflow.base.boundary.temperature import TemperatureProfile, BoundaryTemperature, \
    TemperatureTemporalDistributionSpecification, TemperatureTemporalDistribution
from foamflow.coredb import coredb
from foamflow.coredb.models_db import ModelsDB
from foamflow.view.widgets.number_input_dialog import PolynomialDialog
from .temperature_widget_ui import Ui_temperatureWidget


class TemperatureWidget(QWidget):
    RELATIVE_XPATH = '/temperature'

    def __init__(self, xpath, bcid):
        super().__init__()
        self._ui = Ui_temperatureWidget()
        self._ui.setupUi(self)

        self._temporalDistributionRadios = EnumButtonGroup()

        self._bcid = bcid
        self._on = ModelsDB.isEnergyModelOn()

        self._xpath = xpath + self.RELATIVE_XPATH
        self._piecewiseLinear = None
        self._polynomial = None
        self._spatialDistribution = None

        self._dialog = None

        self._ui.profileType.addItem(self.tr("Constant"), TemperatureProfile.CONSTANT)
        self._ui.profileType.addItem(self.tr("Spatial Distribution"), TemperatureProfile.SPATIAL_DISTRIBUTION)
        self._ui.profileType.addItem(self.tr("Temporal Distribution"), TemperatureProfile.TEMPORAL_DISTRIBUTION)

        self._temporalDistributionRadios.addEnumButton(self._ui.piecewiseLinear,
                                                       TemperatureTemporalDistributionSpecification.PIECEWISE_LINEAR)
        self._temporalDistributionRadios.addEnumButton(self._ui.polynomial,
                                                       TemperatureTemporalDistributionSpecification.POLYNOMIAL)

        self._connectSignalsSlots()

    def on(self):
        return self._on

    def data(self):
        if not self._on:
            return None

        data = BoundaryTemperature(profile=self._ui.profileType.currentData())

        if data.profile == TemperatureProfile.CONSTANT:
            data.constant = str(PFloat(self._ui.temperature.text(), self.tr("Temperature")))
        elif data.profile == TemperatureProfile.SPATIAL_DISTRIBUTION:
            data.spatialDistribution = self._spatialDistribution
        elif data.profile == TemperatureProfile.TEMPORAL_DISTRIBUTION:
            specification =self._temporalDistributionRadios.checkedData()
            if specification == TemperatureTemporalDistributionSpecification.PIECEWISE_LINEAR:
                data.temporalDistribution = TemperatureTemporalDistribution(specification=specification,
                                                                            piecewiseLinear=self._piecewiseLinear)
            elif specification == TemperatureTemporalDistributionSpecification.POLYNOMIAL:
                data.temporalDistribution = TemperatureTemporalDistribution(specification=specification,
                                                                            polynomial=self._polynomial)

        return data

    def validate(self):
        if not self._on:
            return True, ''

        try:
            profile = self._ui.profileType.currentData()
            if profile == TemperatureProfile.CONSTANT:
                PFloat(self._ui.temperature.text(), self.tr("Temperature"))
            elif profile == TemperatureProfile.SPATIAL_DISTRIBUTION:
                if self._spatialDistribution is None and not coredb.CoreDB().exists(self._xpath + '/spatialDistribution'):
                    return False, self.tr('Edit Spatial Temperature Distribution.')
            elif profile == TemperatureProfile.TEMPORAL_DISTRIBUTION:
                specification = self._temporalDistributionRadios.checkedData()
                if specification == TemperatureTemporalDistributionSpecification.PIECEWISE_LINEAR:
                    if (self._piecewiseLinear is None
                            and not coredb.CoreDB().exists(self._xpath + '/temporalDistribution/piecewiseLinear')):
                        return False, self.tr('Edit Temperature Piecewise Linear Distribution.')
                    # FF-P006 b9-1 P1: the stored default is t=0 T=0, which
                    # used to pass and write a 0 K inlet. Every T is absolute.
                    rows = (self._piecewiseLinear.data() if self._piecewiseLinear is not None
                            else TemporalScalarList.fromElement(coredb.CoreDB().getElement(
                                self._xpath + '/temporalDistribution/piecewiseLinear')).data())
                    if not rows or any(float(row[1]) <= 0 for row in rows):
                        return False, self.tr(
                            'Every temperature in the piecewise linear distribution must be a '
                            'positive absolute temperature (K). Edit the distribution.')
                    # FA-A79-12: Function1 Table exits on a time that does not
                    # increase (OpenFOAM 13 Table.C:55-81).
                    for i in range(1, len(rows)):
                        if float(rows[i][0]) <= float(rows[i - 1][0]):
                            return False, self.tr(
                                'Row {0} of the piecewise linear distribution: the times must '
                                'increase strictly. Edit the distribution.').format(i + 1)
                elif specification == TemperatureTemporalDistributionSpecification.POLYNOMIAL:
                    polynomial = self._polynomial
                    if polynomial is None:
                        polynomial = coredb.CoreDB().getValue(self._xpath + '/temporalDistribution/polynomial')
                    if not polynomial:
                        return False, self.tr('Edit Temperature Polynomial Distribution.')
                    # FF-P006 b9-1 P1: the stored default "0" wrote T(t) = 0 K.
                    # The first coefficient is the temperature at t = 0.
                    coefficients = str(polynomial).split()
                    if not coefficients or float(coefficients[0]) <= 0:
                        return False, self.tr(
                            'The polynomial temperature at t = 0 (its first coefficient) must be '
                            'a positive absolute temperature (K). Edit the polynomial.')
        except (LookupError, ValueError, TypeError, AttributeError) as e:
            return False, str(e)

        return True, ''

    def load(self):
        if not self._on:
            return

        db = coredb.CoreDB()
        self._ui.profileType.setCurrentIndex(
            self._ui.profileType.findData(TemperatureProfile(db.getValue(self._xpath + '/profile'))))
        self._ui.temperature.setText(db.getValue(self._xpath + '/constant'))
        self._temporalDistributionRadios.setCheckedData(
            TemperatureTemporalDistributionSpecification(db.getValue(self._xpath + '/temporalDistribution/specification')))

        self._profileTypeChanged()

    def appendToWriter(self, writer):
        """
        Append this widget's data to the writer so that it is saved by the parent dialog.
        After the writer's writing, it is recommended to call completeWriting or rollbackWriting
        to delete unnecessary spatial distribution file data from the FileDB.

        Args:
            writer: CoreDBWriter created by the dialog containing this widget.

        Returns:
            True if the data is valid, False otherwise

        """
        if not self._on:
            return True

        profile = self._ui.profileType.currentData()
        _queue.queue_profile(writer, self._xpath, profile.value, self._ui.temperature.text(), self._labels())

        # the rule of boundary.fields group temperature (commands/boundary/temperature_queue.py): the
        # profile, and for a constant the temperature as typed, queued with the labels the writer
        # names in its errors; any other profile is queued after its checks (below).

        return True

    def _connectSignalsSlots(self):
        self._ui.profileType.currentIndexChanged.connect(self._profileTypeChanged)
        self._ui.spatialDistributionEdit.clicked.connect(self._onSpatialDistributionEdit)
        self._temporalDistributionRadios.selectionChanged.connect(self._onTemporalDistributionTypeChanged)
        self._ui.piecewiseLinearEdit.clicked.connect(self._onPiecewiseLinearEdit)
        self._ui.polynomialEdit.clicked.connect(self._onPolynomialEdit)

    def _profileTypeChanged(self):
        profile = self._ui.profileType.currentData()
        self._ui.constant.setVisible(profile == TemperatureProfile.CONSTANT)
        self._ui.spatialDistribution.setVisible(profile == TemperatureProfile.SPATIAL_DISTRIBUTION)
        self._ui.temporalDistribution.setVisible(profile == TemperatureProfile.TEMPORAL_DISTRIBUTION)

    @qasync.asyncSlot()
    async def _onSpatialDistributionEdit(self):
        if self._spatialDistribution is None:
            self._spatialDistribution = SpatialScalarList.fromElement(
                coredb.CoreDB().getElement(self._xpath + '/spatialDistribution'))

        dialog = SimpleSheetDialog(self, self.tr('Spatial Distribution'), ['x', 'y', 'z', 'T'],
                                   self._spatialDistribution.data())
        try:
            self._spatialDistribution = SpatialScalarList(await dialog.show())
        except asyncio.exceptions.CancelledError:
            return

    def _onTemporalDistributionTypeChanged(self, type_):
        self._ui.piecewiseLinearEdit.setVisible(type_ == TemperatureTemporalDistributionSpecification.PIECEWISE_LINEAR)
        self._ui.polynomialEdit.setVisible(type_ == TemperatureTemporalDistributionSpecification.POLYNOMIAL)

    @qasync.asyncSlot()
    async def _onPiecewiseLinearEdit(self):
        if self._piecewiseLinear is None:
            self._piecewiseLinear = TemporalScalarList.fromElement(
                coredb.CoreDB().getElement(self._xpath + '/temporalDistribution/piecewiseLinear'))

        dialog = SimpleSheetDialog(self, self.tr('Temporal Distribution'), ['t', 'T'],
                                   self._piecewiseLinear.data())
        try:
            self._piecewiseLinear = TemporalScalarList(await dialog.show())
        except asyncio.exceptions.CancelledError:
            return

    def _onPolynomialEdit(self):
        if self._polynomial is None:
            db = coredb.CoreDB()
            self._polynomial = db.getValue(self._xpath + '/temporalDistribution/polynomial')

        self._dialog = PolynomialDialog(self, self.tr("Temporal Distribution"), self._polynomial, "a")
        self._dialog.accepted.connect(self._polynomialAccepted)
        self._dialog.open()

    def _piecewiseLinearAccepted(self):
        self._piecewiseLinear = self._dialog.getValues()

    def _polynomialAccepted(self):
        self._polynomial = self._dialog.getValues()

    def freezeProfileToConstant(self):
        self._ui.profileType.setCurrentIndex(0)
        self._ui.profileType.setEnabled(False)


# triage17 (2026-10-17). A Spatial Distribution table with fewer than three
# points passed `validate` as soon as the element existed (the stored default
# is ONE row of zeros) and v13 then stopped the solver in
# pointToPointPlanarInterpolation::calcCoordinateSystem: "Only 1 provided. Need
# at least three non-colinear points to be able to interpolate." Same family
# as FF-P006 b9-1 (a stored default that passes and writes a broken case).
_V13_PLANAR_MIN_POINTS = 3
_validate_before_spatial_points = TemperatureWidget.validate


def _validate_spatial_points(self):
    valid, msg = _validate_before_spatial_points(self)
    if (not valid or not self._on
            or self._ui.profileType.currentData() != TemperatureProfile.SPATIAL_DISTRIBUTION):
        return valid, msg
    table = self._spatialDistribution
    if table is None:
        try:
            table = SpatialScalarList.fromElement(
                coredb.CoreDB().getElement(self._xpath + '/spatialDistribution'))
        except (AttributeError, LookupError, ValueError, IndexError):
            return valid, msg
    if len(table.data()) < _V13_PLANAR_MIN_POINTS:
        return False, self.tr('Spatial Temperature Distribution needs at least three '
                              'non-colinear points: OpenFOAM interpolates the table over the patch.')
    return valid, msg


TemperatureWidget.validate = _validate_spatial_points


# R5 (2026-10-24). Flow Rate Inlet, Intake Fan and Free Stream called
# `freezeProfileToConstant` on load, so their Spatial/Temporal items were shown
# in a disabled combo, and `appendToWriter` above persisted only a constant
# ("Only Velocity Inlet."). OpenFOAM v13 accepts both forms on these patches:
# the T writer (openfoam/boundary_conditions/t.py) already emits
# timeVaryingMappedFixedValue / uniformFixedValue for any boundary type whose
# stored profile is not constant -- Velocity Inlet reaches it through
# BoundaryTemperature.applyToDB. These dialogs now reach the same applyToDB
# through the writer they already pass in, so the table or polynomial the user
# edited is saved in the same transaction as the profile.
#
# Pressure Inlet stays frozen: its constant is a TOTAL temperature (T0 of
# inletOutletTotalTemperature), and v13 reads T0 as a fixed scalarField
# (totalTemperatureFvPatchScalarField.H:90), never a Function1 or a mapped
# table, so no profile there keeps its meaning.
from foamflow.commands.boundary import temperature as _temperature, temperature_queue as _queue
_append_constant_only = TemperatureWidget.appendToWriter


def _appendToWriterWithDistribution(self, writer):
    if not _append_constant_only(self, writer):
        return False
    if self._on and self._ui.profileType.currentData() != TemperatureProfile.CONSTANT:
        # Not every caller validates first: FreeStreamDialog._accept saves without
        # ConditionalWidgetHelper.validateWidgets, so a 0 K default table would be
        # persisted. Every caller catches ValueError and shows it (R5).
        valid, msg = self.validate()
        if not valid:
            raise ValueError(msg)
        if self._ui.profileType.currentData() == TemperatureProfile.SPATIAL_DISTRIBUTION:
            rows = (self._spatialDistribution.data() if self._spatialDistribution is not None
                    else _temperature.stored_rows(coredb.CoreDB(), self._xpath, 'spatialDistribution', 4))
            refused = _queue.spatial_refusal(rows, {'spatial_positive': self.tr(
                'Every temperature in the spatial distribution must be a '
                'positive absolute temperature (K). Edit the distribution.')})
            if refused:
                raise ValueError(refused)
        _queue.queue_distribution(writer, self._xpath, *self._distribution(), labels=self._labels())
    return True


def _distribution(self):
    """profile, constant, specification, spatial rows, piecewise rows, polynomial, outlet patch:
    the edited tables / polynomial, None where the stored one is kept."""
    profile = self._ui.profileType.currentData()
    spec = self._temporalDistributionRadios.checkedData()
    mapped = profile == TemperatureProfile.OUTLET_MAPPED
    return (profile.value, self._ui.temperature.text() if mapped else None, spec.value if spec else None,
            self._spatialDistribution.data() if self._spatialDistribution is not None else None,
            self._piecewiseLinear.data() if self._piecewiseLinear is not None else None,
            self._polynomial, (self._outletPatch.currentData() or '') if mapped else '')


def _labels(self):
    return {'profile': self.tr('Temperature Profile'), 'constant': self.tr('Temperature')}


def _offerProfiles(self, *profiles):
    """Leave only `profiles` (TemperatureProfile values) selectable.

    Pressure Inlet offers Constant and Spatial (T0 is a per-face field in
    v13, not a Function1). Free Stream offers all three: inletOutlet, its
    temporal form uniformInletOutlet, and a per-face inletValue (t.py foot).
    """
    allowed = {TemperatureProfile(p) for p in profiles}
    for i in reversed(range(self._ui.profileType.count())):  # FF-0800: never constructible here (T0 is a
        if self._ui.profileType.itemData(i) not in allowed:  # scalarField, totalTemperatureFvPatchScalarField.H:90):
            self._ui.profileType.removeItem(i)  # not listed
    if self._ui.profileType.currentData() not in allowed:
        self._ui.profileType.setCurrentIndex(
            self._ui.profileType.findData(TemperatureProfile.CONSTANT))


TemperatureWidget.appendToWriter = _appendToWriterWithDistribution
TemperatureWidget._distribution = _distribution
TemperatureWidget._labels = _labels
TemperatureWidget.offerProfiles = _offerProfiles


# GAP-V03-34: Temperature profile "Mapped from an outlet" (outletMappedUniformInlet, written by
# t.py _constructOutletMappedT): the constant row stays as the starting temperature and an
# outlet patch row is added. Dialogs that call offerProfiles (Pressure Inlet, Free Stream)
# do not list it (FF-0800).
_init_before_outlet_mapped = TemperatureWidget.__init__
_changed_before_outlet_mapped = TemperatureWidget._profileTypeChanged
_data_before_outlet_mapped = TemperatureWidget.data
_validate_before_outlet_mapped = TemperatureWidget.validate
_load_before_outlet_mapped = TemperatureWidget.load


def _initWithOutletMapped(self, xpath, bcid):
    _init_before_outlet_mapped(self, xpath, bcid)
    from PySide6.QtWidgets import QComboBox, QFormLayout
    from foamflow.coredb.boundary_db import BoundaryDB
    self._ui.profileType.addItem(self.tr('Mapped from an outlet (outletMappedUniformInlet)'),
                                 TemperatureProfile.OUTLET_MAPPED)
    self._outletMappedWidget = QWidget(self._ui.groupBox)
    self._outletMappedWidget.setObjectName('temperatureOutletMapped')
    form = QFormLayout(self._outletMappedWidget)
    self._outletPatch = QComboBox(self._outletMappedWidget)
    self._outletPatch.setObjectName('temperatureOutletPatch')
    try:
        rname = BoundaryDB.getBoundaryRegion(bcid)
        for b, name, _type in coredb.CoreDB().getBoundaryConditions(rname):
            if str(b) != str(bcid):
                self._outletPatch.addItem(name, name)
    except LookupError:     # DFX-A3: a boundary the CoreDB does not hold has no other patches
        import logging
        logging.getLogger(__name__).warning('boundary %s is not in the case; no outlet patch to offer',
                                            bcid, exc_info=True)
    form.addRow(self.tr('Outlet Patch'), self._outletPatch)
    self._ui.verticalLayout_2.addWidget(self._outletMappedWidget)
    self._profileTypeChanged()


def _profileTypeChangedWithOutletMapped(self):
    _changed_before_outlet_mapped(self)
    mapped = self._ui.profileType.currentData() == TemperatureProfile.OUTLET_MAPPED
    if hasattr(self, '_outletMappedWidget'):
        self._outletMappedWidget.setVisible(mapped)
    if mapped:
        self._ui.constant.setVisible(True)


def _dataWithOutletMapped(self):
    if self._on and self._ui.profileType.currentData() == TemperatureProfile.OUTLET_MAPPED:
        return BoundaryTemperature(profile=TemperatureProfile.OUTLET_MAPPED,
                                   constant=str(PFloat(self._ui.temperature.text(), self.tr('Temperature'))),
                                   outletPatch=self._outletPatch.currentData() or '')
    return _data_before_outlet_mapped(self)


def _validateWithOutletMapped(self):
    if self._on and self._ui.profileType.currentData() == TemperatureProfile.OUTLET_MAPPED:
        try:
            PFloat(self._ui.temperature.text(), self.tr('Temperature'))
        except (ValueError, TypeError) as e:
            return False, str(e)
        if not self._outletPatch.currentData():
            return False, self.tr('Choose the outlet patch whose temperature the inlet takes.')
        return True, ''
    return _validate_before_outlet_mapped(self)


def _loadWithOutletMapped(self):
    _load_before_outlet_mapped(self)
    if not self._on:
        return
    db = coredb.CoreDB()
    if db.exists(self._xpath + '/outletPatch'):
        idx = self._outletPatch.findData(db.getValue(self._xpath + '/outletPatch'))
        if idx >= 0:
            self._outletPatch.setCurrentIndex(idx)
    self._profileTypeChanged()


TemperatureWidget.__init__ = _initWithOutletMapped
TemperatureWidget._profileTypeChanged = _profileTypeChangedWithOutletMapped
TemperatureWidget.data = _dataWithOutletMapped
TemperatureWidget.validate = _validateWithOutletMapped
TemperatureWidget.load = _loadWithOutletMapped

# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# A number-conversion refusal names the field, says why and what to enter, as the operation answers
# it (commands/boundary/numbers.py): this module's checks use the family's PFloat (range texts unchanged).
from foamflow.commands.boundary.numbers import PFloat  # noqa: E402,F811


# ------------------------------------------------------- FF-0459 (BND2, 2026-11-19; module tail)
# One code path: on the dialog's batch writer the widget queues boundary.fields.set with group
# temperature (one_operation.temperature_of_widget: the profile, the constant, the edited tables),
# the operation an API client calls; the former body (the profile queue and its checks) still runs
# first on a scratch writer as the widget's own checks (it raises on a refused table). No project
# open (or not a batch writer): the former body, as before.
_appendToWriter_before_route = TemperatureWidget.appendToWriter


def _TemperatureWidget_appendToWriter_routed(self, writer):
    from foamflow.coredb.coredb_writer import CoreDBWriter
    from foamflow.view.widgets import input_route
    from . import one_operation as _one
    if not input_route.can_queue(writer):
        return _appendToWriter_before_route(self, writer)
    if not _appendToWriter_before_route(self, CoreDBWriter()):      # its own checks (a scratch writer)
        return False
    group = _one.temperature_of_widget(self)
    if group is not None:
        _one.queue_on(writer, 'boundary.fields.set',
                      {'bcid': int(self._bcid), 'values': {}, 'groups': {'temperature': group}})
    return True


_TemperatureWidget_appendToWriter_routed.__wrapped__ = _appendToWriter_before_route
TemperatureWidget.appendToWriter = _TemperatureWidget_appendToWriter_routed

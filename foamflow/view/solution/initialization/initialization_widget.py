#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging
from pathlib import Path
from typing import Optional
from enum import Enum, auto
from math import sqrt

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QWidget, QMessageBox, QPushButton, QHBoxLayout,
                               QSizePolicy, QGroupBox, QVBoxLayout,
                               QTableWidget, QTableWidgetItem, QHeaderView)

from foamflow_core.math import calculateDirectionsByRotation
from foamflow_core.pfloat import PFloat
from widgets.flat_push_button import FlatPushButton
from foamflow.view.theming import themedIcon

from foamflow.app import app
from foamflow.base.base import DirectionSpecificationMethod
from foamflow.base.boundary.temperature import TemperatureProfile
from foamflow.base.boundary.turbulence import KEpsilonSpecification, KOmegaSpecification
from foamflow.base.boundary.velocity_inlet import VelocitySpecification, VelocityProfile
from foamflow.base.material.material import UNIVERSAL_GAS_CONSTANT
from foamflow.base.region.region_data import RegionInitialization, RegionInitialValues
from foamflow.base.region.region_patch import RegionInitializationPatch
from foamflow.base.xml_helper import Vector
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
from foamflow.coredb.boundary_db import SpalartAllmarasSpecification
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.initialization_db import InitializationDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.project import Project
from foamflow.coredb.region_db import RegionDB, DEFAULT_REGION_NAME
from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB, RANSModel
from foamflow.mesh.vtk_loader import hexActor, cylinderActor, sphereActor
from foamflow.view.widgets.species_widget import SpeciesWidget
from foamflow.view.widgets.user_defined_scalars_widget import UserDefinedScalarsWidget
from foamflow.view.widgets.volume_fraction_widget import VolumeFractionWidget
from .initialization_widget_ui import Ui_initializationWidget
from .section_dialog import SectionDialog


logger = logging.getLogger(__name__)

# Sentinel distinguishing "argument not passed" from an explicit None (which is a
# meaningful value meaning the region-level initialValues container).
_UNSET = object()


class OptionType(Enum):
    OFF = auto()
    SET_FIELDS = auto()
    MAP_FIELDS = auto()
    POTENTIAL_FLOW = auto()


class SectionRow(QWidget):
    doubleClicked = Signal()
    toggled = Signal(bool)
    eyeToggled = Signal(bool)

    def __init__(self, name, rname):
        super().__init__()

        self._name = name
        self._rname = rname
        self._key = f'{rname}:{name}'
        object_name = f'initializationSection_{rname}_{name}'
        self.setObjectName(object_name)
        self._actor = None

        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self._eye = QPushButton(self)
        self._eye.setObjectName(f'{object_name}_eye')
        self._eyeOn: bool = False
        self._eye.setIcon(themedIcon('eye-off-outline'))
        self._eye.setFlat(True)
        self._eye.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self._eye.clicked.connect(self.onClicked)

        layout.addWidget(self._eye)

        self._button = FlatPushButton(self)
        self._button.setObjectName(f'{object_name}_button')
        self._button.setStyleSheet('text-align: left;')
        self._button.setText(name)
        self._button.setCheckable(True)
        self._button.toggled.connect(self.toggled)
        self._button.doubleClicked.connect(self.doubleClicked)
        self._button.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

        layout.addWidget(self._button)

    @property
    def name(self):
        return self._name

    @name.setter
    def name(self, value):
        self._name = value
        self._button.setText(value)

    @property
    def key(self):
        return f'{self._rname}:{self._name}'

    def actor(self):
        if self._actor is None:
            db = coredb.CoreDB()
            xpath = f'/regions/region[name="{self._rname}"]/initialization/advanced/sections/section[name="{self._name}"]'

            typeString = db.getValue(xpath + '/type')
            if typeString == 'hex':
                self._actor = hexActor(db.getVector(xpath + '/point1'), db.getVector(xpath + '/point2'))
            elif typeString == 'cylinder':
                self._actor = cylinderActor(db.getVector(xpath + '/point1'),
                                            db.getVector(xpath + '/point2'),
                                            float(db.getValue(xpath + '/radius')))
            elif typeString == 'sphere':
                self._actor = sphereActor(db.getVector(xpath + '/point1'), float(db.getValue(xpath + '/radius')))
            elif typeString == 'cellZone':
                self._actor = app.cellZoneActor(int(db.getValue(xpath + '/cellZone')))

        return self._actor

    def isDisplayOn(self):
        return self._eyeOn

    def onClicked(self, checked):
        if self._eyeOn:
            self.displayOff()
        else:
            self.displayOn()

        self.eyeToggled.emit(self._eyeOn)

    def check(self):
        self._button.setChecked(True)

    def uncheck(self):
        self._button.setChecked(False)

    def displayOn(self):
        self._eyeOn = True
        self._eye.setIcon(themedIcon('eye-outline'))

    def displayOff(self):
        self._eyeOn = False
        self._eye.setIcon(themedIcon('eye-off-outline'))

    def removeActor(self):
        self._actor = None


class AdditionalFieldsWidget(QGroupBox):
    def __init__(self, rname, section=None):
        super().__init__()
        self._rname = rname
        # When bound to a named initialization section (advanced/sections/section),
        # the widget authors that section's wildcard scalarFields container instead
        # of the region-level initialValues one. Vector fields are region-level only
        # (InitializationDB has no per-section vector storage), so they are hidden in
        # section mode.
        self._section = section
        self._hadScalarFields = False
        self._hadVectorFields = False
        self.setObjectName('additionalFields')
        self.setTitle(self.tr('Additional Fields'))

        layout = QVBoxLayout(self)
        self._scalarTable = self._table(['Field', 'Value'])
        self._scalarTable.setObjectName('additionalScalarFields')
        self._vectorTable = self._table(['Field', 'X', 'Y', 'Z'])
        self._vectorTable.setObjectName('additionalVectorFields')

        scalarButtons = QHBoxLayout()
        addScalar = QPushButton(self.tr('Add Scalar'), self)
        addScalar.setObjectName('addScalarField')
        removeScalar = QPushButton(self.tr('Remove Scalar'), self)
        removeScalar.setObjectName('removeScalarField')
        addScalar.clicked.connect(lambda: self._addScalarRow('', '0'))
        removeScalar.clicked.connect(lambda: self._removeCurrentRow(self._scalarTable))
        scalarButtons.addWidget(addScalar)
        scalarButtons.addWidget(removeScalar)
        scalarButtons.addStretch()

        vectorButtons = QHBoxLayout()
        addVector = QPushButton(self.tr('Add Vector'), self)
        addVector.setObjectName('addVectorField')
        removeVector = QPushButton(self.tr('Remove Vector'), self)
        removeVector.setObjectName('removeVectorField')
        addVector.clicked.connect(lambda: self._addVectorRow('', [0, 0, 0]))
        removeVector.clicked.connect(lambda: self._removeCurrentRow(self._vectorTable))
        vectorButtons.addWidget(addVector)
        vectorButtons.addWidget(removeVector)
        vectorButtons.addStretch()

        layout.addWidget(self._scalarTable)
        layout.addLayout(scalarButtons)
        layout.addWidget(self._vectorTable)
        layout.addLayout(vectorButtons)

        # Per-section additional fields cover scalars only (no per-section vector
        # storage), so hide the vector controls when bound to a section.
        if self._section is not None:
            self._vectorTable.setVisible(False)
            addVector.setVisible(False)
            removeVector.setVisible(False)

    def _table(self, headers):
        table = QTableWidget(0, len(headers), self)
        table.setHorizontalHeaderLabels(headers)
        table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        table.verticalHeader().setVisible(False)
        table.setMinimumHeight(96)
        return table

    def _removeCurrentRow(self, table):
        row = table.currentRow()
        if row >= 0:
            table.removeRow(row)

    def _setItem(self, table, row, column, value):
        table.setItem(row, column, QTableWidgetItem(str(value)))

    def _addScalarRow(self, name, value):
        row = self._scalarTable.rowCount()
        self._scalarTable.insertRow(row)
        self._setItem(self._scalarTable, row, 0, name)
        self._setItem(self._scalarTable, row, 1, value)

    def _addVectorRow(self, name, value):
        row = self._vectorTable.rowCount()
        self._vectorTable.insertRow(row)
        self._setItem(self._vectorTable, row, 0, name)
        for col, component in enumerate(value, start=1):
            self._setItem(self._vectorTable, row, col, component)

    def _itemText(self, table, row, column):
        item = table.item(row, column)
        return item.text().strip() if item is not None else ''

    def load(self):
        self._scalarTable.setRowCount(0)
        self._vectorTable.setRowCount(0)
        scalarFields = InitializationDB.getScalarFields(self._rname, self._section)
        vectorFields = {} if self._section is not None else InitializationDB.getVectorFields(self._rname)
        self._hadScalarFields = bool(scalarFields)
        self._hadVectorFields = bool(vectorFields)
        for name, value in scalarFields.items():
            self._addScalarRow(name, value)
        for name, value in vectorFields.items():
            self._addVectorRow(name, value)

    def setScalarFields(self, fields):
        self._scalarTable.setRowCount(0)
        for name, value in fields.items():
            self._addScalarRow(name, value)

    def setVectorFields(self, fields):
        self._vectorTable.setRowCount(0)
        for name, value in fields.items():
            self._addVectorRow(name, value)

    def scalarFields(self):
        fields = {}
        for row in range(self._scalarTable.rowCount()):
            name = self._itemText(self._scalarTable, row, 0)
            value = self._itemText(self._scalarTable, row, 1)
            if name:
                fields[name] = value
        return fields

    def vectorFields(self):
        fields = {}
        for row in range(self._vectorTable.rowCount()):
            name = self._itemText(self._vectorTable, row, 0)
            if name:
                fields[name] = [
                    self._itemText(self._vectorTable, row, 1) or '0',
                    self._itemText(self._vectorTable, row, 2) or '0',
                    self._itemText(self._vectorTable, row, 3) or '0',
                ]
        return fields

    def validate(self):
        try:
            for name, value in self.scalarFields().items():
                PFloat(value, self.tr('Additional scalar field ') + name)
            for name, vec in self.vectorFields().items():
                for label, value in zip(('X', 'Y', 'Z'), vec):
                    PFloat(value, self.tr('Additional vector field ') + name + ' ' + label)
        except ValueError as e:
            return False, str(e)
        return True, ''

    def appendToWriter(self, writer: CoreDBWriter, section=_UNSET):
        # `section` overrides the bound section (needed by SectionDialog CREATE where
        # the section name is only known at accept time). Defaults to self._section.
        section = self._section if section is _UNSET else section
        scalarFields = self.scalarFields()
        vectorFields = {} if section is not None else self.vectorFields()
        if scalarFields or self._hadScalarFields:
            writer.callFunction(
                InitializationDB.setScalarFields,
                (self._rname, section, scalarFields),
                self.tr('Additional scalar fields'))
        if section is None and (vectorFields or self._hadVectorFields):
            writer.callFunction(
                InitializationDB.setVectorFields,
                (self._rname, vectorFields),
                self.tr('Additional vector fields'))
        return True


class ImportedFieldsWidget(QGroupBox):
    """Initialise named fields from an existing solution directory.

    Uniform initial values describe a flow; some cases start from a converged
    FIELD instead. pitzDailyScalarTransport transports a scalar on a frozen flux
    lifted out of a prior pitzDaily run -- 24170 face fluxes that no initial
    value can express, and which the solver must not rebuild from
    linearInterpolate(U) & Sf because that flux is not conservative.

    Both inputs must be filled for anything to happen, so an empty panel cannot
    silently pull in a whole directory.
    """

    def __init__(self, rname):
        super().__init__()
        self._rname = rname
        self.setObjectName('importedFields')
        self.setTitle(self.tr('Initialize From Existing Solution'))
        self.setToolTip(self.tr(
            'Copy fields from a previous run into the start time, instead of '
            'initializing them from the values above.'))

        from PySide6.QtWidgets import QFormLayout, QLineEdit
        layout = QFormLayout(self)

        self._sourceDirectory = QLineEdit(self)
        self._sourceDirectory.setObjectName('importSourceDirectory')
        self._sourceDirectory.setPlaceholderText(
            self.tr('path to a time directory, e.g. ../pitzDaily/287'))
        self._sourceDirectory.setToolTip(self.tr(
            'Directory holding the fields to import. Each named field is read '
            'from here and re-written into the start time with a corrected '
            'header; its values are preserved exactly.'))

        self._browse = QPushButton(self.tr('Browse...'), self)
        self._browse.setObjectName('importSourceBrowse')
        self._browse.clicked.connect(self._selectDirectory)
        row = QHBoxLayout()
        row.addWidget(self._sourceDirectory)
        row.addWidget(self._browse)
        layout.addRow(self.tr('Source Directory'), row)

        self._fields = QLineEdit(self)
        self._fields.setObjectName('importFieldNames')
        self._fields.setPlaceholderText(self.tr('none'))
        self._fields.setToolTip(self.tr(
            'Space-separated field names to import, e.g. "phi". An imported '
            'field replaces the one this page would otherwise generate.'))
        layout.addRow(self.tr('Fields'), self._fields)

    def _xpath(self):
        return RegionDB.getXPath(self._rname) + '/initialization/importedFields'

    def _selectDirectory(self):
        from PySide6.QtWidgets import QFileDialog
        selected = QFileDialog.getExistingDirectory(
            self, self.tr('Select a time directory to import fields from'),
            self._sourceDirectory.text())
        if selected:
            self._sourceDirectory.setText(selected)

    def load(self):
        db = coredb.CoreDB()
        xpath = self._xpath()
        try:
            self._sourceDirectory.setText(db.getValue(xpath + '/sourceDirectory') or '')
            self._fields.setText(db.getValue(xpath + '/fields') or '')
        except LookupError:
            # A project written before the node existed and not yet migrated.
            self._sourceDirectory.clear()
            self._fields.clear()

    def validate(self):
        """Probe the filesystem before the save, not after.

        A directory that does not exist, or one missing a named field, would
        otherwise surface as a generation-time crash long after the page was
        accepted.
        """
        directory = self._sourceDirectory.text().strip()
        names = self._fields.text().split()
        if names and not directory:
            return False, self.tr('Imported fields need a source directory.')
        if not (directory and names):
            return True, ''
        source = Path(directory).expanduser()
        if not source.is_dir():
            return False, self.tr(
                'Import source directory "{}" does not exist.').format(directory)
        missing = [n for n in names if not (source / n).is_file()]
        if missing:
            return False, self.tr(
                'Import source directory has no field(s): {}.').format(', '.join(missing))
        return True, ''

    def _ensureNode(self, db) -> bool:
        """Create <importedFields> when the project predates it.

        The element is minOccurs="0" and is absent from the seed config, so a
        freshly created project has no such node and writer.append raises
        LookupError -- which rolls back the WHOLE page save, not just this
        control. It is the tail of the `initialization` xs:sequence, so a plain
        append is at the right schema position.
        """
        xpath = self._xpath()
        if db.exists(xpath):
            return True
        try:
            from lxml import etree
            parent = db.getElement(RegionDB.getXPath(self._rname) + '/initialization')
            if parent is None:
                return False
            ns = 'https://foamflow.org'
            element = etree.SubElement(parent, f'{{{ns}}}importedFields')
            etree.SubElement(element, f'{{{ns}}}sourceDirectory').text = ''
            etree.SubElement(element, f'{{{ns}}}fields').text = ''
            return True
        except Exception:
            logger.exception('could not create %s', xpath)
            return False

    def appendToWriter(self, writer: CoreDBWriter):
        directory = self._sourceDirectory.text().strip()
        names = self._fields.text().split()
        db = coredb.CoreDB()
        xpath = self._xpath()
        # Nothing configured and no node yet: leave the document alone rather
        # than adding an empty element to every project that opens this page.
        if not (directory or names) and not db.exists(xpath):
            return True
        if not self._ensureNode(db):
            return False
        writer.append(xpath + '/sourceDirectory', directory,
                      self.tr('Import source directory'))
        writer.append(xpath + '/fields', ' '.join(names), self.tr('Imported fields'))
        return True


class InitializationWidget(QWidget):
    displayChecked = Signal(SectionRow)
    displayUnchecked = Signal(SectionRow)

    def __init__(self, rname: str):
        super().__init__()
        self._ui = Ui_initializationWidget()
        self._ui.setupUi(self)

        self._rname = rname
        self._initialValuesPath = f'regions/region[name="{rname}"]/initialization/initialValues'
        self._dialog = None
        self._sectionDialog: Optional[SectionDialog] = None
        self._rows = {}
        self._currentRow: Optional[SectionRow] = None

        self._volumeFractionWidget = None
        self._scalarsWidget = None
        self._speciesWidget = None
        self._additionalFieldsWidget = AdditionalFieldsWidget(rname)
        self._importedFieldsWidget = ImportedFieldsWidget(rname)

        # Direct turbulence seeds, in the same group as the intensity/ratio
        # inputs they override.
        #
        # The GUI derives k, epsilon and omega from scale-of-velocity,
        # turbulent intensity and viscosity ratio. That describes a FLOW, which
        # is the right model when a user is specifying one. A reference case
        # that simply states its seeds is describing a FIELD, and the two are
        # not interchangeable: no (intensity, ratio) pair reproduces
        # weirOverflow's k 0.00414 with epsilon 4.39e-05. omega is worse -- the
        # derivation pins it to epsilon/(0.09k), so a specific k AND omega was
        # inexpressible.
        #
        # Blank means "derive", so these are inert until something is typed.
        from PySide6.QtWidgets import QFormLayout, QLineEdit
        self._directSeedEdits = {}
        self._directSeedLabels = {}
        _turb_form = self._ui.turbulentViscosityRatio.parentWidget().layout()
        if isinstance(_turb_form, QFormLayout):
            for _leaf, _object_name, _label, _tip in (
                ('turbulentKineticEnergy', 'initialK', self.tr('k [m²/s²]'),
                 self.tr('Turbulent kinetic energy. Blank derives it from the '
                         'velocity scale and intensity above.')),
                ('turbulentDissipationRate', 'initialEpsilon',
                 self.tr('epsilon [m²/s³]'),
                 self.tr('Dissipation rate. Blank derives it from k and the '
                         'viscosity ratio.')),
                ('specificDissipationRate', 'initialOmega', self.tr('omega [1/s]'),
                 self.tr('Specific dissipation rate. Blank derives it from k '
                         'and the viscosity ratio.')),
                ('modifiedTurbulentViscosity', 'initialNuTilda',
                 self.tr('nuTilda [m²/s]'),
                 self.tr('Spalart-Allmaras working variable. Blank uses the '
                         'derived turbulent viscosity, which is not the same '
                         'quantity — the SA tutorials state nuTilda directly.')),
                ('turbulentViscosityValue', 'initialNut', self.tr('nut [m²/s]'),
                 self.tr('Turbulent (eddy) viscosity stated outright. Blank '
                         'derives it from the viscosity ratio, or from k with '
                         'epsilon/omega when those are given. Unlike the seeds '
                         'above, an explicit 0 is honoured.')),
            ):
                _edit = QLineEdit(self)
                _edit.setObjectName(_object_name)
                _edit.setPlaceholderText(self.tr('derived'))
                _edit.setToolTip(_tip)
                _turb_form.addRow(_label, _edit)
                self._directSeedEdits[_leaf] = _edit
                self._directSeedLabels[_leaf] = _label

        mid = RegionDB.getMaterial(self._rname)
        if MaterialDB.isFluid(mid):
            volumeFractionWidget = VolumeFractionWidget(rname)
            scalarsWidget = UserDefinedScalarsWidget(rname)
            speciesWidget = SpeciesWidget(mid)

            if volumeFractionWidget.on():
                self._volumeFractionWidget = volumeFractionWidget
                self._ui.initialValuesLayout.addWidget(self._volumeFractionWidget)

            if scalarsWidget.on():
                self._scalarsWidget = scalarsWidget
                self._ui.initialValuesLayout.addWidget(self._scalarsWidget)

            if speciesWidget.on():
                self._speciesWidget = speciesWidget
                self._ui.initialValuesLayout.addWidget(self._speciesWidget)
        else:
            self._ui.velocity.hide()
            self._ui.properties.layout().setRowVisible(self._ui.pressure, False)
            self._ui.turbulence.hide()

        self._ui.initialValuesLayout.addWidget(self._additionalFieldsWidget)
        self._ui.initialValuesLayout.addWidget(self._importedFieldsWidget)

        self._updateEnabled()
        self._connectSignalsSlots()

    def load(self):
        db = coredb.CoreDB()

        boundaries = coredb.CoreDB().getBoundaryConditions(self._rname)
        self._ui.computeFrom.blockSignals(True)
        self._ui.computeFrom.clear()
        for bcid, bcname, bctypestr in boundaries:
            if BoundaryType(bctypestr) in [BoundaryType.VELOCITY_INLET, BoundaryType.FREE_STREAM, BoundaryType.FAR_FIELD_RIEMANN]:
                self._ui.computeFrom.addItem(bcname, bcid)
        self._ui.computeFrom.setEnabled(self._ui.computeFrom.count() > 0)
        self._ui.computeFrom.setCurrentIndex(0 if self._ui.computeFrom.count() else -1)
        self._ui.computeFrom.blockSignals(False)

        self._ui.xVelocity.setText(db.getValue(self._initialValuesPath + '/velocity/x'))
        self._ui.yVelocity.setText(db.getValue(self._initialValuesPath + '/velocity/y'))
        self._ui.zVelocity.setText(db.getValue(self._initialValuesPath + '/velocity/z'))
        self._ui.pressure.setText(db.getValue(self._initialValuesPath + '/pressure'))
        self._ui.temperature.setText(db.getValue(self._initialValuesPath + '/temperature'))
        self._ui.scaleOfVelocity.setText(db.getValue(self._initialValuesPath + '/scaleOfVelocity'))
        self._ui.turbulentIntensity.setText(db.getValue(self._initialValuesPath + '/turbulentIntensity'))
        self._ui.turbulentViscosityRatio.setText(db.getValue(self._initialValuesPath + '/turbulentViscosity'))
        self._ui.intermittency.setText(db.getValue(self._initialValuesPath + '/intermittency'))
        self._ui.momentumThicknessRe.setText(db.getValue(self._initialValuesPath + '/momentumThicknessRe'))
        if db.exists(self._initialValuesPath + '/reynoldsStress'):
            self._ui.reynoldsStress.setText(
                db.getValue(self._initialValuesPath + '/reynoldsStress') or '0')
        for leaf, edit in self._directSeedEdits.items():
            path = self._initialValuesPath + '/' + leaf
            edit.setText(db.getValue(path) or '' if db.exists(path) else '')

        turbulenceModel = TurbulenceModelsDB.getModel()
        self._ui.temperature.setEnabled(ModelsDB.isEnergyModelOn())
        self._ui.turbulence.setDisabled(turbulenceModel in (TurbulenceModel.INVISCID, TurbulenceModel.LAMINAR))
        self._ui.turbulentIntensity.setDisabled(
            turbulenceModel == TurbulenceModel.SPALART_ALLMARAS
            or TurbulenceModelsDB.getDESRansModel() == RANSModel.SPALART_ALLMARAS
            or TurbulenceModelsDB.isLESSpalartAllmarasModel()
        )
        self._ui.intermittency.setEnabled(turbulenceModel == TurbulenceModel.TRANSITION_SST)
        self._ui.momentumThicknessRe.setEnabled(turbulenceModel == TurbulenceModel.TRANSITION_SST)
        # R is only a field for the Reynolds-stress closures, which the coarse
        # enum buckets under k-epsilon — gate on the precise registry key.
        self._ui.reynoldsStress.setEnabled(
            TurbulenceModelsDB.getModelKey() in ('LRR', 'SSG'))

        if self._volumeFractionWidget:
            self._volumeFractionWidget.load(self._initialValuesPath + '/volumeFractions')

        if self._scalarsWidget:
            self._scalarsWidget.load(self._initialValuesPath + '/userDefinedScalars')

        if self._speciesWidget:
            self._speciesWidget.load(f'{self._initialValuesPath}/species')

        self._additionalFieldsWidget.load()
        self._importedFieldsWidget.load()

        sections: list[str] = db.getList(f'/regions/region[name="{self._rname}"]/initialization/advanced/sections/section/name')
        for name in sections:
            if name in self._rows:
                self._rows[name].displayOff()
            else:
                self._addSectionRow(name)

    def validate(self) -> tuple[bool, str]:
        if self._volumeFractionWidget:
            valid, msg = self._volumeFractionWidget.validate()
            if not valid:
                return valid, msg

        if self._scalarsWidget:
            valid, msg = self._scalarsWidget.validate()
            if not valid:
                return valid, msg

        if self._speciesWidget:
            valid, msg = self._speciesWidget.validate()
            if not valid:
                return valid, msg

        valid, msg = self._additionalFieldsWidget.validate()
        if not valid:
            return valid, msg

        valid, msg = self._importedFieldsWidget.validate()
        if not valid:
            return valid, msg

        rname = DEFAULT_REGION_NAME if self._rname == '' else self._rname
        try:
            PFloat(self._ui.xVelocity.text(),
                   self.tr('X-Velocity of region [{}]').format(rname))
            PFloat(self._ui.yVelocity.text(),
                   self.tr('Y-Velocity of region [{}]').format(rname))
            PFloat(self._ui.zVelocity.text(),
                   self.tr('Z-Velocity of region [{}]').format(rname))
            PFloat(self._ui.pressure.text(),
                   self.tr('Pressure of region [{}]').format(rname))
            if self._ui.temperature.isEnabled():
                PFloat(self._ui.temperature.text(),
                       self.tr('Temperature of region [{}]').format(rname))
            PFloat(self._ui.scaleOfVelocity.text(),
                   self.tr('Scale of Velocity of region [{}]').format(rname))
            if self._ui.turbulentIntensity.isEnabled():
                PFloat(self._ui.turbulentIntensity.text(),
                       self.tr('Turbulent Intensity of region [{}]').format(rname),
                       low=0, high=100)
            if self._ui.turbulentViscosityRatio.isEnabled():
                PFloat(self._ui.turbulentViscosityRatio.text(),
                       self.tr('Turbulent Viscosity Ratio of region [{}]').format(rname))
            if self._ui.intermittency.isEnabled():
                PFloat(self._ui.intermittency.text(),
                       self.tr('Intermittency of region [{}]').format(rname),
                       low=0, high=1)
            if self._ui.momentumThicknessRe.isEnabled():
                PFloat(self._ui.momentumThicknessRe.text(),
                       self.tr('Transition onset momentum-thickness Re of region [{}]').format(rname),
                       low=0)
            if self._ui.reynoldsStress.isEnabled():
                PFloat(self._ui.reynoldsStress.text() or '0',
                       self.tr('Reynolds stress of region [{}]').format(rname),
                       low=0)
        except ValueError as e:
            return False, str(e)

        return True, ''

    async def appendToWriter(self, writer):
        if (self._volumeFractionWidget
                and not await self._volumeFractionWidget.appendToWriter(
                    writer, self._initialValuesPath + '/volumeFractions')):
            return False

        if (self._scalarsWidget
                and not self._scalarsWidget.appendToWriter(writer, self._initialValuesPath + '/userDefinedScalars')):
            return False

        if (self._speciesWidget
                and not await self._speciesWidget.appendToWriter(writer, f'{self._initialValuesPath}/species')):
            return False

        if not self._additionalFieldsWidget.appendToWriter(writer):
            return False

        if not self._importedFieldsWidget.appendToWriter(writer):
            return False

        # Direct turbulence seeds. Written only when filled in; an empty field
        # means "derive", which is the default behaviour.
        #
        # These sit MID-sequence, so a missing element cannot simply be appended:
        # addElementFromString adds at the end, and the last slots belong to
        # scalarFields/vectorFields (themselves created that way). Appending here
        # made the document schema-invalid and aborted the whole page save.
        # Insert at the schema position instead.
        db = coredb.CoreDB()
        for leaf, edit in self._directSeedEdits.items():
            text = edit.text().strip()
            if not text:
                continue
            path = self._initialValuesPath + '/' + leaf
            if not db.exists(path) and not self._insertInitialValueLeaf(db, leaf):
                logger.warning('could not create %s; seed %s not applied',
                               path, text)
                continue
            # A real label: it is the undo/redo description the user sees, and
            # None leaves the entry blank in the history.
            writer.append(path, text, self._directSeedLabels.get(leaf, leaf))

        return True

    # Sequence order of initialValues, used to place a missing optional leaf.
    _INITIAL_VALUE_ORDER = (
        'velocity', 'pressure', 'temperature', 'scaleOfVelocity',
        'turbulentIntensity', 'turbulentViscosity', 'intermittency',
        'momentumThicknessRe', 'reynoldsStress',
        'turbulentKineticEnergy', 'turbulentDissipationRate',
        'specificDissipationRate', 'modifiedTurbulentViscosity',
        'volumeFractions', 'userDefinedScalars', 'species',
        'scalarFields', 'vectorFields', 'turbulentViscosityValue',
    )

    def _insertInitialValueLeaf(self, db, leaf: str) -> bool:
        """Create a missing optional initialValues leaf at its schema position.

        Projects written by a build that predates one of these elements have no
        such leaf. `xs:sequence` means position matters, so the new element goes
        before the first sibling that follows it in the schema order rather than
        at the end.
        """
        try:
            from lxml import etree
            parent = db.getElement(self._initialValuesPath)
            if parent is None:
                return False
            ns = 'https://foamflow.org'
            element = etree.Element(f'{{{ns}}}{leaf}')
            element.text = '0'
            following = self._INITIAL_VALUE_ORDER[
                self._INITIAL_VALUE_ORDER.index(leaf) + 1:]
            for index, child in enumerate(parent):
                if etree.QName(child).localname in following:
                    parent.insert(index, element)
                    return True
            parent.append(element)
            return True
        except Exception:
            logger.debug('insert of initialValues/%s failed', leaf, exc_info=True)
            return False

    def data(self):
        rname = DEFAULT_REGION_NAME if self._rname == '' else self._rname

        return RegionInitializationPatch(
            rname=self._rname,
            patch=RegionInitialization(
                initialValues=RegionInitialValues(
                    velocity=Vector(x=PFloat(self._ui.xVelocity.text(),
                                             self.tr('X-Velocity of region [{}]').format(rname)),
                                    y=PFloat(self._ui.yVelocity.text(),
                                             self.tr('Y-Velocity of region [{}]').format(rname)),
                                    z=PFloat(self._ui.zVelocity.text(),
                                             self.tr('Z-Velocity of region [{}]').format(rname))),
                    pressure=str(PFloat(self._ui.pressure.text(),
                                        self.tr('Pressure of region [{}]').format(rname))),
                    temperature=str(PFloat(self._ui.temperature.text(),
                                           self.tr('Temperature of region [{}]').format(rname))),
                    scaleOfVelocity=str(PFloat(self._ui.scaleOfVelocity.text(),
                                               self.tr('Scale of Velocity of region [{}]').format(rname))),
                    turbulentIntensity=str(PFloat(self._ui.turbulentIntensity.text(),
                                                  self.tr('Turbulent Intensity of region [{}]').format(rname),
                                                  low=0, high=100)),
                    turbulentViscosity=str(PFloat(self._ui.turbulentViscosityRatio.text(),
                                                  self.tr('Turbulent Viscosity of region [{}]').format(rname))),
                    intermittency=str(PFloat(self._ui.intermittency.text(),
                                             self.tr('Intermittency of region [{}]').format(rname),
                                             low=0, high=1)),
                    momentumThicknessRe=str(PFloat(self._ui.momentumThicknessRe.text(),
                                                   self.tr('Transition onset momentum-thickness Re of region [{}]').format(rname),
                                                   low=0)),
                    reynoldsStress=str(PFloat(self._ui.reynoldsStress.text() or '0',
                                              self.tr('Reynolds stress of region [{}]').format(rname),
                                              low=0)))))

    def _connectSignalsSlots(self):
        Project.instance().solverStatusChanged.connect(self._updateEnabled)

        self._ui.computeFrom.activated.connect(self._onComputeFromChanged)
        self._ui.create.clicked.connect(self._createOption)
        self._ui.delete_.clicked.connect(self._deleteOption)
        self._ui.edit.clicked.connect(self._editOption)

    def _updateEnabled(self):
        self._ui.initialValues.setEnabled(not WorkflowAPIFacade.instance().is_solver_active())
        self._ui.advanced.setEnabled(not WorkflowAPIFacade.instance().is_solver_active())

    def _onComputeFromChanged(self):
        bcid = self._ui.computeFrom.currentData()
        if bcid is None:
            return
        self._computeFromBoundary(bcid)

    def _createOption(self):
        self._sectionDialog = SectionDialog(self, self._rname)
        self._sectionDialog.accepted.connect(self._updateSectionList)
        self._sectionDialog.open()

    def _deleteOption(self):
        if self._currentRow is None:
            QMessageBox.warning(self, self.tr('Warning'), self.tr('Please select a section to edit'))
            return

        button = QMessageBox.question(self, self.tr('Alert'), self.tr('Delete selected section?'))
        if button == QMessageBox.StandardButton.No:
            return

        sectionPath = f'/regions/region[name="{self._rname}"]/initialization/advanced/sections/section[name="{self._currentRow.name}"]'

        writer = CoreDBWriter()
        writer.removeElement(sectionPath)

        errorCount = writer.write()
        if errorCount > 0:
            QMessageBox.critical(self, self.tr('Input Error'), writer.firstError().toMessage())
            return

        row = self._rows.pop(self._currentRow.name)
        if row.isDisplayOn():
            self.displayUnchecked.emit(row)

        self._ui.sectionListLayout.removeWidget(self._currentRow)
        self._currentRow.close()
        self._currentRow = None

    def _editOption(self):
        if self._currentRow is None:
            QMessageBox.warning(self, self.tr('Warning'), self.tr('Please select a section to edit'))
            return

        self._sectionDialog = SectionDialog(self, self._rname, self._currentRow.name)
        self._sectionDialog.accepted.connect(self._updateSectionList)
        self._sectionDialog.open()

    def _updateSectionList(self):
        if self._sectionDialog is None:
            return

        name = self._sectionDialog.sectionName

        if name in self._rows:
            row = self._rows[name]
            self.displayUnchecked.emit(row)
            row.removeActor()
            if row.isDisplayOn():
                self.displayChecked.emit(row)
        else:
            self._addSectionRow(name)

        self._sectionDialog = None

    def _rowSelectionChanged(self, checked):
        row: SectionRow = self.sender()
        if checked:
            self._currentRow = row
            for r in self._rows.values():
                if r != row:
                    r.uncheck()
        else:
            if row == self._currentRow:
                row.check()

    def _rowDoubleClicked(self):
        row: SectionRow = self.sender()
        self._currentRow = row
        for r in self._rows.values():
            if r != row:
                r.uncheck()

        self._editOption()

    def _rowEyeToggled(self, checked):
        row: SectionRow = self.sender()

        if checked:
            self.displayChecked.emit(row)
        else:
            self.displayUnchecked.emit(row)

    def _addSectionRow(self, name):
        row = SectionRow(name, self._rname)
        self._rows[name] = row
        row.toggled.connect(self._rowSelectionChanged)
        row.doubleClicked.connect(self._rowDoubleClicked)
        row.eyeToggled.connect(self._rowEyeToggled)
        idx = self._ui.sectionListLayout.count() - 1
        self._ui.sectionListLayout.insertWidget(idx, row)

    def _computeFromBoundary(self, bcid: int):
        db = CoreDBReader()  # Not "coredb" because Parsed data is required rather than raw USER PARAMETERS
        bctype = BoundaryDB.getBoundaryType(bcid)
        xpath = BoundaryDB.getXPath(bcid)

        v = self._safeFloat(self._ui.scaleOfVelocity.text(), 1.0)

        # Velocity
        if bctype == BoundaryType.VELOCITY_INLET:
            spec = VelocitySpecification(db.getValue(xpath + '/velocityInlet/velocity/specification'))
            if spec == VelocitySpecification.COMPONENT:
                profile = VelocityProfile(db.getValue(xpath + '/velocityInlet/velocity/component/profile'))
                if profile == VelocityProfile.CONSTANT:
                    ux = db.getValue(xpath + '/velocityInlet/velocity/component/constant/x')
                    uy = db.getValue(xpath + '/velocityInlet/velocity/component/constant/y')
                    uz = db.getValue(xpath + '/velocityInlet/velocity/component/constant/z')
                    self._ui.xVelocity.setText(ux)
                    self._ui.yVelocity.setText(uy)
                    self._ui.zVelocity.setText(uz)
                    v = sqrt(float(ux)**2 + float(uy)**2 + float(uz)**2)
                    self._ui.scaleOfVelocity.setText(str(v))
        elif bctype == BoundaryType.FREE_STREAM:
            dx, dy, dz = db.getFlowDirection(xpath + '/freeStream/flowDirection')
            dMag = sqrt(dx ** 2 + dy ** 2 + dz ** 2)
            if dMag <= 0:
                logger.warning("Cannot compute initialization from freeStream boundary %s: zero flow direction", bcid)
                return
            speed = db.getValue(xpath + '/freeStream/speed')
            am = float(speed) / dMag

            self._ui.xVelocity.setText(str(am * dx))
            self._ui.yVelocity.setText(str(am * dy))
            self._ui.zVelocity.setText(str(am * dz))
            self._ui.scaleOfVelocity.setText(speed)
        elif bctype == BoundaryType.FAR_FIELD_RIEMANN:
            spec = DirectionSpecificationMethod(db.getValue(xpath + '/farFieldRiemann/flowDirection/specificationMethod'))
            drag = db.getVector(xpath + '/farFieldRiemann/flowDirection/dragDirection')
            lift = db.getVector(xpath + '/farFieldRiemann/flowDirection/liftDirection')
            if spec == DirectionSpecificationMethod.AOA_AOS:
                drag, lift = calculateDirectionsByRotation(drag, lift,
                                                        float(db.getValue(xpath + '/farFieldRiemann/flowDirection/angleOfAttack')),
                                                        float(db.getValue(xpath + '/farFieldRiemann/flowDirection/angleOfSideslip')))

            dx, dy, dz = drag  # Flow Direction
            gamma = 1.4
            mw = db.getMolecularWeight(MaterialDB.getMaterialComposition(xpath + '/species', RegionDB.getMaterial(self._rname)))
            a = sqrt(gamma * (UNIVERSAL_GAS_CONSTANT / mw) * float(db.getValue(xpath + '/farFieldRiemann/staticTemperature')))
            mInf = float(db.getValue(xpath + '/farFieldRiemann/machNumber'))
            dMag = sqrt(dx ** 2 + dy ** 2 + dz ** 2)
            if dMag <= 0:
                logger.warning("Cannot compute initialization from farFieldRiemann boundary %s: zero flow direction", bcid)
                return
            am = a * mInf / dMag

            self._ui.xVelocity.setText(str(am * dx))
            self._ui.yVelocity.setText(str(am * dy))
            self._ui.zVelocity.setText(str(am * dz))

            v = a * mInf
            self._ui.scaleOfVelocity.setText(str(v))

        # pressure
        if bctype == BoundaryType.FREE_STREAM:
            self._ui.pressure.setText(db.getValue(xpath + '/freeStream/pressure'))
        elif bctype == BoundaryType.FAR_FIELD_RIEMANN:
            self._ui.pressure.setText(db.getValue(xpath + '/farFieldRiemann/staticPressure'))

        # temperature
        if bctype in [BoundaryType.VELOCITY_INLET, BoundaryType.FREE_STREAM]:
            if ModelsDB.isEnergyModelOn():
                tProfile = TemperatureProfile(db.getValue(xpath + '/temperature/profile'))
                if tProfile == TemperatureProfile.CONSTANT:
                    self._ui.temperature.setText(db.getValue(xpath + '/temperature/constant'))
        elif bctype == BoundaryType.FAR_FIELD_RIEMANN:
            self._ui.temperature.setText(db.getValue(xpath + '/farFieldRiemann/staticTemperature'))

        # turbulence intensity
        # turbulence viscosity
        nu = self._boundaryKinematicViscosity(db, xpath)
        if nu is not None and (turbulenceModel := TurbulenceModelsDB.getRASModel()):
            if turbulenceModel == TurbulenceModel.K_EPSILON:
                i, b = self._getTurbulenceFromKEpsilonBoundary(db, xpath, v, nu)
                self._setTextIfValue(self._ui.turbulentIntensity, i)
                self._setTextIfValue(self._ui.turbulentViscosityRatio, b)
            elif turbulenceModel == TurbulenceModel.K_OMEGA or turbulenceModel == TurbulenceModel.TRANSITION_SST:
                i, b = self._getTurbulenceFromKOmegaBoundary(db, xpath, v, nu)
                self._setTextIfValue(self._ui.turbulentIntensity, i)
                self._setTextIfValue(self._ui.turbulentViscosityRatio, b)

                if turbulenceModel == TurbulenceModel.TRANSITION_SST:
                    self._setTextIfValue(
                        self._ui.intermittency,
                        self._getOptionalValue(db, xpath + '/turbulence/transitionSST/intermittency'))
                    self._setTextIfValue(
                        self._ui.momentumThicknessRe,
                        self._getOptionalValue(db, xpath + '/turbulence/transitionSST/momentumThicknessRe'))
            elif turbulenceModel == TurbulenceModel.SPALART_ALLMARAS:
                b = self._getTurbulenceFromSpalartAllmarasBoundary(db, xpath, v, nu)
                self._setTextIfValue(self._ui.turbulentViscosityRatio, b)
            elif turbulenceModel == TurbulenceModel.DES:
                ransModel = TurbulenceModelsDB.getDESRansModel()
                if ransModel == RANSModel.SPALART_ALLMARAS:
                    b = self._getTurbulenceFromSpalartAllmarasBoundary(db, xpath, v, nu)
                    self._setTextIfValue(self._ui.turbulentViscosityRatio, b)
                elif ransModel == RANSModel.K_OMEGA_SST:
                    i, b = self._getTurbulenceFromKOmegaBoundary(db, xpath, v, nu)
                    self._setTextIfValue(self._ui.turbulentIntensity, i)
                    self._setTextIfValue(self._ui.turbulentViscosityRatio, b)

        # volume fraction
        if bctype == BoundaryType.VELOCITY_INLET:
            if self._volumeFractionWidget:
                self._volumeFractionWidget.load(xpath + '/volumeFractions')

        # UDS
        if bctype in [BoundaryType.VELOCITY_INLET, BoundaryType.FREE_STREAM]:
            if self._scalarsWidget:
                self._scalarsWidget.load(xpath + '/userDefinedScalars')

        # species
        if bctype in [BoundaryType.VELOCITY_INLET, BoundaryType.FREE_STREAM]:
            if self._speciesWidget:
                self._speciesWidget.load(xpath + '/species')

    def _safeFloat(self, value, default=None):
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    def _getOptionalValue(self, db, xpath: str):
        try:
            if hasattr(db, 'exists') and not db.exists(xpath):
                return None
            return db.getValue(xpath)
        except Exception:
            logger.debug("Optional initialization source value missing: %s", xpath, exc_info=True)
            return None

    def _setTextIfValue(self, widget, value):
        if value is not None:
            widget.setText(str(value))

    def _boundaryKinematicViscosity(self, db: CoreDBReader, xpath: str):
        p = self._safeFloat(self._ui.pressure.text())
        t = self._safeFloat(self._ui.temperature.text())
        if p is None or t is None:
            return None

        try:
            material = MaterialDB.getMaterialComposition(xpath + '/species', RegionDB.getMaterial(self._rname))
            rho = db.getDensity(material, t, p)
            mu = db.getViscosity(material, t)
        except Exception:
            logger.debug("Could not compute boundary material properties for %s", xpath, exc_info=True)
            return None

        return mu / rho if rho > 0 else mu

    def _safeRatio(self, numerator: float, denominator: float):
        if abs(denominator) <= 1e-300:
            return None
        return numerator / denominator


    def _getTurbulenceFromKEpsilonBoundary(self, db: CoreDBReader, xpath: str, v: float, nu: float) -> tuple[str, str]:
        try:
            spec = KEpsilonSpecification(db.getValue(xpath + '/turbulence/k-epsilon/specification'))
            if spec == KEpsilonSpecification.INTENSITY_AND_VISCOSITY_RATIO:
                i = db.getValue(xpath + '/turbulence/k-epsilon/turbulentIntensity')
                b = db.getValue(xpath + '/turbulence/k-epsilon/turbulentViscosityRatio')
                return i, b
            elif spec == KEpsilonSpecification.K_AND_EPSILON:
                k = float(db.getValue(xpath + '/turbulence/k-epsilon/turbulentKineticEnergy'))
                e = float(db.getValue(xpath + '/turbulence/k-epsilon/turbulentDissipationRate'))
                i = self._safeRatio(sqrt(k / 1.5), v)
                nut = self._safeRatio(0.09 * k * k, e)
                b = self._safeRatio(nut, nu) if nut is not None else None
                return str(i) if i is not None else None, str(b) if b is not None else None
        except Exception:
            logger.debug("Could not compute k-epsilon initialization from %s", xpath, exc_info=True)
        return None, None

    def _getTurbulenceFromKOmegaBoundary(self, db: CoreDBReader, xpath: str, v: float, nu: float) -> tuple[str, str]:
        try:
            spec = KOmegaSpecification(db.getValue(xpath + '/turbulence/k-omega/specification'))
            if spec == KOmegaSpecification.INTENSITY_AND_VISCOSITY_RATIO:
                i = db.getValue(xpath + '/turbulence/k-omega/turbulentIntensity')
                b = db.getValue(xpath + '/turbulence/k-omega/turbulentViscosityRatio')
                return i, b
            elif spec == KOmegaSpecification.K_AND_OMEGA:
                k = float(db.getValue(xpath + '/turbulence/k-omega/turbulentKineticEnergy'))
                w = float(db.getValue(xpath + '/turbulence/k-omega/specificDissipationRate'))
                i = self._safeRatio(sqrt(k / 1.5), v)
                nut = self._safeRatio(k, w)
                b = self._safeRatio(nut, nu) if nut is not None else None
                return str(i) if i is not None else None, str(b) if b is not None else None
        except Exception:
            logger.debug("Could not compute k-omega initialization from %s", xpath, exc_info=True)
        return None, None

    def _getTurbulenceFromSpalartAllmarasBoundary(self, db: CoreDBReader, xpath: str, v: float, nu: float) -> str:
        try:
            spec = SpalartAllmarasSpecification(db.getValue(xpath + '/turbulence/spalartAllmaras/specification'))
            if spec == SpalartAllmarasSpecification.TURBULENT_VISCOSITY_RATIO:
                return db.getValue(xpath + '/turbulence/spalartAllmaras/turbulentViscosityRatio')
            elif spec == SpalartAllmarasSpecification.MODIFIED_TURBULENT_VISCOSITY:
                nuTilda = float(db.getValue(xpath + '/turbulence/spalartAllmaras/modifiedTurbulentViscosity'))
                b = self._safeRatio(nuTilda, nu)
                return str(b) if b is not None else None
        except Exception:
            logger.debug("Could not compute Spalart-Allmaras initialization from %s", xpath, exc_info=True)
        return None

#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import re
import logging
from pathlib import Path
from typing import Optional
from enum import Enum, auto
from math import sqrt

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (QWidget, QMessageBox, QPushButton, QHBoxLayout,
                               QSizePolicy, QGroupBox, QVBoxLayout,
                               QTableWidget, QTableWidgetItem, QHeaderView, QCheckBox)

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
from foamflow.core_utils import tasks
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.coredb.boundary_db import BoundaryDB, BoundaryType
from foamflow.coredb.boundary_db import SpalartAllmarasSpecification
from foamflow.coredb.coredb_reader import CoreDBReader
from foamflow.commands.initialization import page_rules
from foamflow.coredb.initialization_db import InitializationDB
from foamflow.coredb.material_db import MaterialDB
from foamflow.coredb.models_db import ModelsDB
from foamflow.coredb.project import Project
from foamflow.coredb.region_db import RegionDB, DEFAULT_REGION_NAME
from foamflow.coredb.turbulence_model_db import TurbulenceModel, TurbulenceModelsDB, RANSModel
from foamflow.mesh.mesh_model import pendingCellZoneInfo
from foamflow.mesh.vtk_loader import hexActor, cylinderActor, sphereActor
from foamflow.view.widgets.species_widget import SpeciesWidget
from foamflow.view.widgets.user_defined_scalars_widget import UserDefinedScalarsWidget
from foamflow.view.widgets.volume_fraction_widget import VolumeFractionWidget
from foamflow.openfoam import imported_fields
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
                self._actor = app.cellZoneActor(int(db.getValue(xpath + '/cellZone'))) if app.cellZoneActorsLoaded() else None

        return self._actor

    def pendingZoneInfo(self):
        """The lazy cell-zone ActorInfo of a cellZone section whose surface is not built
        yet (FRZ-01: built off the GUI thread before the section is shown), else None."""
        if self._actor is not None or not app.cellZoneActorsLoaded():
            return None
        db = coredb.CoreDB()
        xpath = f'/regions/region[name="{self._rname}"]/initialization/advanced/sections/section[name="{self._name}"]'
        if db.getValue(xpath + '/type') != 'cellZone':
            return None
        return pendingCellZoneInfo(int(db.getValue(xpath + '/cellZone')))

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
        """FA-A80-9: field names OpenFOAM accepts (word::valid) and values that
        are numbers; the rule and its texts are
        ``page_rules.check_additional_fields``.

        A row with no name is not a field: scalarFields / vectorFields leave it
        out, so it is neither checked nor written. An empty vector component
        is read as 0.

        Returns ``(True, '')`` or ``(False, the refusal text)``.
        """
        msg = page_rules.check_additional_fields(self.scalarFields(), self.vectorFields())
        return not msg, msg

    def appendToWriter(self, writer, section=_UNSET):
        # `section` overrides the bound section (needed by SectionDialog CREATE where
        # the section name is only known at accept time). Defaults to self._section.
        section = self._section if section is _UNSET else section
        # The wildcard scalar (and, region level only, vector) initial fields,
        # rebuilt when there are rows or there were stored ones, so removing the
        # last row clears what was stored. Vector fields are region-level only
        # (InitializationDB has no per-section vector storage).
        #
        # The steps are ``page_rules.additional_fields_steps``: a store helper
        # of InitializationDB (setScalarFields / setVectorFields), queued on the
        # page's writer and run inside writer.write's transaction.
        page_rules.apply_to_writer(writer, page_rules.additional_fields_steps(
            self._rname, section, self.scalarFields(), self.vectorFields(),
            self._hadScalarFields, self._hadVectorFields))
        return True


# FA-RG2-10: the additional vector fields are read only by the multiphaseEuler writer (per-phase
# U.<phase>, OpenFOAM 13 MovingPhaseModel.C:125-136); elsewhere the table is hidden.
_AdditionalFieldsWidget_load_before_vector_gate = AdditionalFieldsWidget.load


def _AdditionalFieldsWidget_load_with_vector_gate(self):
    _AdditionalFieldsWidget_load_before_vector_gate(self)
    from foamflow.openfoam.v13 import euler_bc_policy
    show = self._section is None and euler_bc_policy.is_multiphase_euler(rname=self._rname)
    for w in (self._vectorTable, self.findChild(QPushButton, 'addVectorField'),
              self.findChild(QPushButton, 'removeVectorField')):
        if w is not None:
            w.setVisible(show)


_AdditionalFieldsWidget_load_with_vector_gate.__wrapped__ = _AdditionalFieldsWidget_load_before_vector_gate
AdditionalFieldsWidget.load = _AdditionalFieldsWidget_load_with_vector_gate


# FA-RG2-8: the field each direct turbulence seed row seeds (the seed gate at the
# module tail shows a row only when the active model solves that field).
_DIRECT_SEED_FIELD = {'turbulentKineticEnergy': 'k', 'turbulentDissipationRate': 'epsilon',
                      'specificDissipationRate': 'omega', 'modifiedTurbulentViscosity': 'nuTilda',
                      'turbulentViscosityValue': 'nut'}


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
        accepted. A relative directory is relative to the case (FA-A80-10); a
        field may be stored compressed, <name>.gz (GG-304). The rule and its
        texts are ``page_rules.check_imported_fields``.
        """
        msg = page_rules.check_imported_fields(self._sourceDirectory.text(), self._fields.text())
        return not msg, msg

    def appendToWriter(self, writer):
        """Queue the imported fields on the page's writer.

        Nothing configured and no node yet: the document is left alone rather
        than adding an empty element to every project that opens this page.

        The element is minOccurs="0" and is absent from the seed config, so a
        freshly created project has no such node and writer.append would raise
        LookupError -- which rolls back the WHOLE page save. FA-A56-2: the node
        is made by a writer item, inside writer.write's transaction, so a failed
        Save rolls it back and configCount moves; addElementFromString places it
        at its schema position (before mapFields, GG-373).

        The steps are ``page_rules.imported_fields_steps``: the directory as
        typed (trimmed) and the field names joined by single spaces, queued on
        the page's writer.
        """
        page_rules.apply_to_writer(writer, page_rules.imported_fields_steps(
            coredb.CoreDB(), self._rname, self._sourceDirectory.text(), self._fields.text()))
        return True


class MapFieldsWidget(QGroupBox):
    """GG-373: initialise the region from a previous case with mapFields.

    Checked, the fields of the source case at the source time are mapped onto
    this mesh before setFields runs (mapFieldsPar in parallel, as
    incompressibleFluid/hopperParticles/hopperEmptying does). Off by default;
    a project that never checks it keeps no <mapFields> block at all.
    """

    def __init__(self, rname):
        super().__init__()
        self._rname = rname
        self.setObjectName('mapFields')
        self.setTitle(self.tr('Initialize From Previous Case'))
        self.setCheckable(True)
        self.setChecked(False)
        self.setToolTip(self.tr(
            'Map the fields of a previous case onto this mesh (mapFields) before '
            'the solver starts. Sections still apply on top of the mapped '
            'fields; Hybrid initialization replaces the mapped interior velocity.'))

        from PySide6.QtWidgets import QCheckBox, QFormLayout, QLineEdit
        layout = QFormLayout(self)

        self._sourceCase = QLineEdit(self)
        self._sourceCase.setObjectName('mapFieldsSourceCase')
        self._sourceCase.setPlaceholderText(self.tr('case folder, e.g. ../hopperInitialState'))
        self._sourceCase.setToolTip(self.tr(
            'Case folder to map from. A relative path is relative to this case.'))
        self._browse = QPushButton(self.tr('Browse...'), self)
        self._browse.setObjectName('mapFieldsSourceBrowse')
        self._browse.clicked.connect(self._selectDirectory)
        row = QHBoxLayout()
        row.addWidget(self._sourceCase)
        row.addWidget(self._browse)
        layout.addRow(self.tr('Source Case'), row)

        self._sourceTime = QLineEdit(self)
        self._sourceTime.setObjectName('mapFieldsSourceTime')
        self._sourceTime.setText('latestTime')
        self._sourceTime.setToolTip(self.tr('A time of the source case, or latestTime.'))
        layout.addRow(self.tr('Source Time'), self._sourceTime)

        self._consistent = QCheckBox(self.tr('Consistent (same geometry and patches)'), self)
        self._consistent.setObjectName('mapFieldsConsistent')
        self._consistent.setChecked(True)
        self._consistent.setToolTip(self.tr(
            'mapFields -consistent. Unchecked, the meshes may differ and patches '
            'are matched by name through system/mapFieldsDict.'))
        layout.addRow(self._consistent)

        self._mapLagrangian = QCheckBox(self.tr('Map Lagrangian particles'), self)
        self._mapLagrangian.setObjectName('mapFieldsLagrangian')
        self._mapLagrangian.setToolTip(self.tr(
            'Also map the particle clouds of the source case.'))
        layout.addRow(self._mapLagrangian)

    def _xpath(self):
        return RegionDB.getXPath(self._rname) + '/initialization/mapFields'

    def _selectDirectory(self):
        from PySide6.QtWidgets import QFileDialog
        selected = QFileDialog.getExistingDirectory(
            self, self.tr('Select the case to map fields from'), self._sourceCase.text())
        if selected:
            self._sourceCase.setText(selected)

    def load(self):
        db = coredb.CoreDB()
        xpath = self._xpath()
        try:
            exists = db.exists(xpath)
            self.setChecked(exists and db.getValue(xpath + '/enabled') == 'true')
            self._sourceCase.setText((db.getValue(xpath + '/sourceCase') if exists else '') or '')
            self._sourceTime.setText((db.getValue(xpath + '/sourceTime') if exists else '') or 'latestTime')
            self._consistent.setChecked(not exists or db.getValue(xpath + '/consistent') == 'true')
            self._mapLagrangian.setChecked(exists and db.getValue(xpath + '/mapLagrangian') == 'true')
        except LookupError:
            self.setChecked(False)

    def _sourcePath(self):
        from foamflow.openfoam.file_system import FileSystem
        source = Path(self._sourceCase.text().strip()).expanduser()
        if not source.is_absolute():
            source = Path(FileSystem.caseRoot()) / source
        return source

    def validate(self):
        if not self.isChecked():
            return True, ''
        if not self._sourceCase.text().strip():
            return False, self.tr('Initialize From Previous Case needs a source case.')
        source = self._sourcePath()
        if not (source / 'system').is_dir():
            return False, self.tr('Source case "{}" is not an OpenFOAM case folder.').format(
                self._sourceCase.text().strip())
        time = self._sourceTime.text().strip()
        if time and time != 'latestTime':
            try:
                float(time)
            except ValueError:
                return False, self.tr('Source time must be a time or latestTime.')
        return True, ''

    def _liveBox(self, name, built):
        """The box on screen: panel_fit.wrapCheckBoxes swaps a long-caption box and deletes this one."""
        return self.findChild(QCheckBox, name) or getattr(self, built)
    _consistent = property(lambda self: self._liveBox('mapFieldsConsistent', '_consistentBuilt'),
                           lambda self, box: setattr(self, '_consistentBuilt', box))
    _mapLagrangian = property(lambda self: self._liveBox('mapFieldsLagrangian', '_lagrangianBuilt'),
                              lambda self, box: setattr(self, '_lagrangianBuilt', box))

    def appendToWriter(self, writer):
        """GG-373: the mapFields block on the writer (page_rules.map_fields_steps; FA-A56-2)."""
        db = coredb.CoreDB()
        if not page_rules.map_fields_written(db, self._rname, self.isChecked()):
            return True
        page_rules.apply_to_writer(writer, page_rules.map_fields_steps(db, self._rname, {
            'enabled': self.isChecked(), 'source_case': self._sourceCase.text(),
            'consistent': self._consistent.isChecked(), 'source_time': self._sourceTime.text(),
            'map_lagrangian': self._mapLagrangian.isChecked()}))
        return True


class InitializationWidget(QWidget):
    displayChecked = Signal(SectionRow)
    displayUnchecked = Signal(SectionRow)

    def __init__(self, rname: str):
        super().__init__()
        self._ui = Ui_initializationWidget()
        self._ui.setupUi(self)
        from foamflow.view.solution.panel_fit import inlineScrollArea
        inlineScrollArea(self._ui)    # UI2 PKG-02: the page scrolls once, not twice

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
        self._mapFieldsWidget = MapFieldsWidget(rname)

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
        self._ui.initialValuesLayout.addWidget(self._mapFieldsWidget)

        self._fit420()
        self._updateEnabled()
        self._connectSignalsSlots()

    def _fit420(self):
        """UI2 PKG-01: fit the fixed 420 px panel (UI-F-008: the two turbulence
        number fields keep room for the long solved values, 140 px)."""
        from foamflow.view.solution.panel_fit import fitPanel
        fitPanel(self, self._ui)
        for edit in (self._ui.turbulentViscosityRatio, self._ui.scaleOfVelocity):
            edit.setMinimumWidth(140)
            edit.setMaximumWidth(140)

    def _updateSectionList(self):
        if self._sectionDialog is None:
            return

        name = self._sectionDialog.sectionName

        if name in self._rows:
            row = self._rows[name]
            self.displayUnchecked.emit(row)
            row.removeActor()
            if row.isDisplayOn():
                self._emitDisplayChecked(row)
        else:
            self._addSectionRow(name)

        self._sectionDialog = None

    def load(self):
        db = coredb.CoreDB()

        boundaries = coredb.CoreDB().getBoundaryConditions(self._rname)
        self._ui.computeFrom.blockSignals(True)
        self._ui.computeFrom.clear()
        for bcid, bcname, bctypestr in boundaries:
            if BoundaryType(bctypestr) in [BoundaryType.VELOCITY_INLET, BoundaryType.FREE_STREAM]:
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
        self._mapFieldsWidget.load()

        # GG-155: a nameless section is listed under its default name; the save names it (no write on load)
        sections: list[str] = page_rules.section_names_shown(db, self._rname)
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

        valid, msg = self._mapFieldsWidget.validate()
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

        if not self._mapFieldsWidget.appendToWriter(writer):
            return False

        # Direct turbulence seeds (``page_rules.seed_steps``): blank derives (FA-A80-7
        # empties a stored seed); a missing leaf is a writer item at its position (FA-A56-2).
        seeds = {leaf: edit.text() for leaf, edit in self._directSeedEdits.items()}
        page_rules.apply_to_writer(writer, page_rules.seed_steps(coredb.CoreDB(), self._rname, seeds))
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
        """A missing optional initialValues leaf, at its schema position (page_rules)."""
        return page_rules.insert_initial_value_leaf(db, self._initialValuesPath, leaf, self._INITIAL_VALUE_ORDER)

    #: the boxes of the tab: value key of ``page_rules.VALUES`` -> the Ui name
    _BOXES = {'x_velocity': 'xVelocity', 'y_velocity': 'yVelocity', 'z_velocity': 'zVelocity',
              'pressure': 'pressure', 'temperature': 'temperature', 'scale_of_velocity': 'scaleOfVelocity',
              'turbulent_intensity': 'turbulentIntensity', 'turbulent_viscosity_ratio': 'turbulentViscosityRatio',
              'intermittency': 'intermittency', 'momentum_thickness_re': 'momentumThicknessRe',
              'reynolds_stress': 'reynoldsStress'}

    def _boxTexts(self):
        return {key: getattr(self._ui, box).text() for key, box in self._BOXES.items()}

    def data(self):
        """The region's initial values as the store patch the region service
        applies (``page_rules.initial_values_patch``: every box, enabled or
        not; ValueError with the page's text for a box that is not a number)."""
        return page_rules.initial_values_patch(self._rname, self._boxTexts())

    def _computeFromBoundary(self, bcid: int):
        """"Compute from" a boundary (``page_rules.compute_from_boundary``): the
        boxes it fills, in order, then the shared inputs reload the boundary's
        blocks."""
        db = CoreDBReader()  # Not "coredb" because Parsed data is required rather than raw USER PARAMETERS
        got = page_rules.compute_from_boundary(
            db, self._rname, bcid, self._boxTexts(),
            lambda key, text: getattr(self._ui, self._BOXES[key]).setText(text))
        load = got['load']
        if 'volume_fractions' in load and self._volumeFractionWidget:
            self._volumeFractionWidget.load(load['volume_fractions'])
        if 'scalars' in load and self._scalarsWidget:
            self._scalarsWidget.load(load['scalars'])
        if 'species' in load and self._speciesWidget:
            self._speciesWidget.load(load['species'])

    def _safeFloat(self, value, default=None):
        return page_rules.safe_float(value, default)

    def _getOptionalValue(self, db, xpath: str):
        return page_rules.optional_value(db, xpath)

    def _setTextIfValue(self, widget, value):
        if value is not None:
            widget.setText(str(value))

    def _boundaryKinematicViscosity(self, db: CoreDBReader, xpath: str):
        return page_rules.boundary_kinematic_viscosity(db, self._rname, xpath, self._ui.pressure.text(),
                                                       self._ui.temperature.text())

    def _safeRatio(self, numerator: float, denominator: float):
        return page_rules.safe_ratio(numerator, denominator)

    def _getTurbulenceFromKEpsilonBoundary(self, db: CoreDBReader, xpath: str, v: float, nu: float) -> tuple[str, str]:
        return page_rules.turbulence_from_k_epsilon(db, xpath, v, nu)

    def _getTurbulenceFromKOmegaBoundary(self, db: CoreDBReader, xpath: str, v: float, nu: float) -> tuple[str, str]:
        return page_rules.turbulence_from_k_omega(db, xpath, v, nu)

    def _getTurbulenceFromSpalartAllmarasBoundary(self, db: CoreDBReader, xpath: str, v: float, nu: float) -> str:
        return page_rules.turbulence_from_spalart_allmaras(db, xpath, v, nu)

    def _deleteOption(self):
        if self._currentRow is None:
            QMessageBox.warning(self, self.tr('Warning'), self.tr('Please select a section to edit'))
            return

        button = QMessageBox.question(self, self.tr('Alert'), self.tr('Delete selected section?'))
        if button == QMessageBox.StandardButton.No:
            return

        writer = page_rules.new_writer()
        page_rules.apply_to_writer(writer, page_rules.delete_section_steps(self._rname, self._currentRow.name))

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

    def _editOption(self):
        if self._currentRow is None:
            QMessageBox.warning(self, self.tr('Warning'), self.tr('Please select a section to edit'))
            return

        self._sectionDialog = SectionDialog(self, self._rname, self._currentRow.name)
        self._sectionDialog.accepted.connect(self._updateSectionList)
        self._sectionDialog.open()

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
            self._emitDisplayChecked(row)
        else:
            self.displayUnchecked.emit(row)

    def _emitDisplayChecked(self, row):
        """displayChecked, once a cell zone's surface is built (off the GUI thread)."""
        info = row.pendingZoneInfo()
        if info is None:
            self.displayChecked.emit(row)
            return
        tasks.spawn(self._emitWhenBuilt(row, info), owner=self, name='cell zone surface')

    async def _emitWhenBuilt(self, row, info):
        from PySide6.QtCore import Qt
        from PySide6.QtGui import QCursor
        from PySide6.QtWidgets import QApplication
        QApplication.setOverrideCursor(QCursor(Qt.CursorShape.WaitCursor))
        try:
            await info.faceAsync()
        except asyncio.CancelledError:
            raise
        except Exception:
            logger.warning('cell zone surface not built', exc_info=True)
        finally:
            QApplication.restoreOverrideCursor()
        if row.isDisplayOn() and self._rows.get(row.name) is row:
            self.displayChecked.emit(row)

    def _addSectionRow(self, name):
        row = SectionRow(name, self._rname)
        self._rows[name] = row
        row.toggled.connect(self._rowSelectionChanged)
        row.doubleClicked.connect(self._rowDoubleClicked)
        row.eyeToggled.connect(self._rowEyeToggled)
        idx = self._ui.sectionListLayout.count() - 1
        self._ui.sectionListLayout.insertWidget(idx, row)


# FA-RG2-8: each direct turbulence seed row is shown only when the active model solves that
# field (registry requiredFields); the reader ignores a seed for a field the model does not solve.
_InitializationWidget_load_before_seed_gate = InitializationWidget.load


def _InitializationWidget_load_with_seed_gate(self, *args, **kwargs):
    result = _InitializationWidget_load_before_seed_gate(self, *args, **kwargs)
    from PySide6.QtWidgets import QFormLayout
    try:
        from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
        model = TurbulenceRegistry.instance().get_model(TurbulenceModelsDB.getModelKey())
    except Exception:
        model = None
    form = self._ui.turbulentViscosityRatio.parentWidget().layout()
    for leaf, edit in getattr(self, '_directSeedEdits', {}).items():
        show = model is None or _DIRECT_SEED_FIELD.get(leaf) in model.required_fields
        if isinstance(form, QFormLayout):
            form.setRowVisible(edit, show)
        else:
            edit.setVisible(show)
    return result


_InitializationWidget_load_with_seed_gate.__wrapped__ = _InitializationWidget_load_before_seed_gate
InitializationWidget.load = _InitializationWidget_load_with_seed_gate


# ---- VF3: Delete of the section list goes through initialization.section.delete ------------------
# The question stays the window's (the operation is destructive: OK of the question is its
# confirm); the old body is kept as InitializationWidget._deleteOptionLocal (no project open only).
def _InitializationWidget_deleteOption_routed(self):
    if not coredb.loaded():
        return self._deleteOptionLocal()
    if self._currentRow is None:
        QMessageBox.warning(self, self.tr('Warning'), self.tr('Please select a section to delete'))
        return

    button = QMessageBox.question(self, self.tr('Alert'), self.tr('Delete selected section?'))
    if button == QMessageBox.StandardButton.No:
        return

    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    try:
        session().call('initialization.section.delete', {'region': self._rname, 'name': self._currentRow.name,
                                                          'confirm': True})
    except CommandError as exc:
        errors = getattr(exc, 'errors', None) or []
        cause = getattr(errors[0], 'cause', None) if errors else None
        if cause is not None:
            from foamflow.coredb.libdb import dbErrorToMessage
            text = dbErrorToMessage(cause)
        else:
            text = errors[0]['message'] if errors else exc.message
        QMessageBox.critical(self, self.tr('Input Error'), text)
        return

    row = self._rows.pop(self._currentRow.name)
    if row.isDisplayOn():
        self.displayUnchecked.emit(row)

    self._ui.sectionListLayout.removeWidget(self._currentRow)
    self._currentRow.close()
    self._currentRow = None


InitializationWidget._deleteOptionLocal = InitializationWidget._deleteOption
_InitializationWidget_deleteOption_routed.__wrapped__ = InitializationWidget._deleteOption
InitializationWidget._deleteOption = _InitializationWidget_deleteOption_routed


# ---- R-SOL (one code path, 2026-11-18): a region tab's part of the page save is the regions
# entry of initialization.page.save; the page sends every tab in one call (initialization_page.py).
# The queuers below are rebound to the operations: each commits its own part through the
# operation an API client calls (the writer argument is not used). Old bodies: appendToWriterLocal.
def _commandRefusal(exc) -> str:
    """The text a refused operation shows (a store refusal: the store's own message)."""
    errors = getattr(exc, 'errors', None) or []
    first = errors[0] if errors else None
    cause = getattr(first, 'cause', None) if first is not None else None
    if cause is not None:
        from foamflow.coredb.libdb import dbErrorToMessage
        try:
            return dbErrorToMessage(cause)
        except Exception:                                   # noqa: BLE001 - not a store error object
            pass
    return first['message'] if first is not None else exc.message


def _AdditionalFieldsWidget_saveValues(self) -> dict:
    """``scalar_fields`` (the whole table) and, when the table is shown (multiphaseEuler),
    ``vector_fields``."""
    out = {'scalar_fields': dict(self.scalarFields())}
    if page_rules.vector_fields_shown(rname=self._rname):
        out['vector_fields'] = {k: list(v) for k, v in self.vectorFields().items()}
    return out


def _ImportedFieldsWidget_saveValues(self) -> dict:
    return {'source_directory': self._sourceDirectory.text(), 'fields': self._fields.text()}


def _MapFieldsWidget_saveValues(self) -> dict:
    return {'enabled': self.isChecked(), 'source_case': self._sourceCase.text(),
            'source_time': self._sourceTime.text(), 'consistent': self._consistent.isChecked(),
            'map_lagrangian': self._mapLagrangian.isChecked()}


def _InitializationWidget_saveValues(self) -> dict:
    """The tab as the ``regions`` entry of ``initialization.page.save``: the boxes and seeds
    the operation offers for this region (a disabled or hidden box keeps what is stored), the
    additional, imported and map fields, and the shared inputs shown."""
    from foamflow.commands.initialization import page_ops
    editable = page_ops._editable(self._rname, page_ops._checked_enabled())
    texts = self._boxTexts()
    out = {'values': {k: texts[k] for k, on in editable.items() if on}}
    seedsEditable = page_ops._seeds_editable(self._rname)
    out['seeds'] = {page_rules.SEEDS[leaf][1]: edit.text() for leaf, edit in self._directSeedEdits.items()
                    if seedsEditable.get(page_rules.SEEDS[leaf][1])}
    out.update(self._additionalFieldsWidget.saveValues())
    out['imported_fields'] = self._importedFieldsWidget.saveValues()
    out['map_fields'] = self._mapFieldsWidget.saveValues()
    if self._volumeFractionWidget:
        out['volume_fractions'] = {str(mid): row.value for mid, row in self._volumeFractionWidget._fractions.items()}
    if self._scalarsWidget:
        from foamflow.commands.inputs import scalars as _scalarRules
        xpath = self._initialValuesPath + '/userDefinedScalars'
        db = coredb.CoreDB()
        # FA-A44-2: a value Compute from filled (not modified) is written when it differs
        out['scalars'] = {str(sid): editor.text() for sid, (_n, editor) in self._scalarsWidget._scalars.items()
                          if editor.isModified()
                          or editor.text().strip() != _scalarRules.stored_value(db, xpath, sid)}
    if self._speciesWidget:
        out['species'] = {str(mid): row[1].text() for mid, row in self._speciesWidget._species.items()}
    return out


def _savePart(widget, op, params, writer=None) -> bool:
    """``op`` with ``params``: queued on the caller's CoreDBWriter (run in its transaction, at this
    place in its order; a refusal is the writer's error), or called now with no writer."""
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    from foamflow.view.widgets import input_route
    if writer is not None and input_route.can_queue(writer):
        input_route.queue(writer, op, params)
        return True
    try:
        session().call(op, params)
    except CommandError as exc:
        QMessageBox.information(widget, widget.tr('Input Error'), _commandRefusal(exc))
        return False
    return True


def _AdditionalFieldsWidget_appendToWriter_routed(self, writer=None, section=_UNSET):
    """The table through its operation: a region's through ``initialization.page.save``, a
    section's through ``initialization.section.edit``."""
    section = self._section if section is _UNSET else section
    if section is not None:
        params = {'region': self._rname, 'name': section, 'scalar_fields': dict(self.scalarFields())}
        if page_rules.vector_fields_shown(section, rname=self._rname):     # FF-0368: a section's vector rows too
            params['vector_fields'] = {k: list(v) for k, v in self.vectorFields().items()}
        return _savePart(self, 'initialization.section.edit', params, writer)
    return _savePart(self, 'initialization.page.save', {'regions': {self._rname: self.saveValues()}}, writer)


def _ImportedFieldsWidget_appendToWriter_routed(self, writer=None):
    return _savePart(self, 'initialization.imported_fields.set', dict(self.saveValues(), region=self._rname), writer)


def _MapFieldsWidget_appendToWriter_routed(self, writer=None):
    return _savePart(self, 'initialization.map_fields.set', dict(self.saveValues(), region=self._rname), writer)


async def _InitializationWidget_appendToWriter_routed(self, writer=None):
    return _savePart(self, 'initialization.page.save', {'regions': {self._rname: self.saveValues()}}, writer)


AdditionalFieldsWidget.saveValues = _AdditionalFieldsWidget_saveValues
ImportedFieldsWidget.saveValues = _ImportedFieldsWidget_saveValues
MapFieldsWidget.saveValues = _MapFieldsWidget_saveValues
InitializationWidget.saveValues = _InitializationWidget_saveValues
AdditionalFieldsWidget.appendToWriterLocal = AdditionalFieldsWidget.appendToWriter
AdditionalFieldsWidget.appendToWriter = _AdditionalFieldsWidget_appendToWriter_routed
ImportedFieldsWidget.appendToWriterLocal = ImportedFieldsWidget.appendToWriter
ImportedFieldsWidget.appendToWriter = _ImportedFieldsWidget_appendToWriter_routed
MapFieldsWidget.appendToWriterLocal = MapFieldsWidget.appendToWriter
MapFieldsWidget.appendToWriter = _MapFieldsWidget_appendToWriter_routed
InitializationWidget.appendToWriterLocal = InitializationWidget.appendToWriter
InitializationWidget.appendToWriter = _InitializationWidget_appendToWriter_routed


# ---- FF-0365 (2026-11-19): Delete with no section selected said "select a section to edit".
# The routed Delete above says "delete"; the former body (_deleteOptionLocal, no project open)
# is wrapped here so its register-cited line stays where it is (FF-H712).
def _InitializationWidget_deleteOptionLocal_text(self):
    if self._currentRow is None:
        QMessageBox.warning(self, self.tr('Warning'), self.tr('Please select a section to delete'))
        return
    return _InitializationWidget_deleteOptionLocal_text.__wrapped__(self)


_InitializationWidget_deleteOptionLocal_text.__wrapped__ = InitializationWidget._deleteOptionLocal
InitializationWidget._deleteOptionLocal = _InitializationWidget_deleteOptionLocal_text


# ---- FF-0367 (2026-11-19): "Compute from" a boundary whose stored flow direction is the zero
# vector raised ValueError out of the slot (coredb_reader.getFlowDirection), and the rule's own
# refusal (a zero angle-of-attack direction) was dropped silently.  Both are now shown, and the
# boxes keep what they held (initialization.compute_from_boundary refuses the same boundary with
# precondition_failed / boundary_unreadable).
def _InitializationWidget_computeFromBoundary_shown(self, bcid: int):
    db = CoreDBReader()  # Not "coredb" because Parsed data is required rather than raw USER PARAMETERS
    put = {}
    try:
        got = page_rules.compute_from_boundary(db, self._rname, bcid, self._boxTexts(),
                                               lambda key, text: put.__setitem__(key, text))
    except ValueError as e:
        QMessageBox.warning(self, self.tr('Compute from'),
                            self.tr('Cannot compute from boundary {0}: {1}').format(
                                BoundaryDB.getBoundaryText(bcid), str(e)))
        return
    if got.get('refused'):
        QMessageBox.warning(self, self.tr('Compute from'),
                            self.tr('Cannot compute from boundary {0}: {1}').format(
                                BoundaryDB.getBoundaryText(bcid), got['refused']))
    for key, text in put.items():
        getattr(self._ui, self._BOXES[key]).setText(text)
    load = got['load']
    if 'volume_fractions' in load and self._volumeFractionWidget:
        self._volumeFractionWidget.load(load['volume_fractions'])
    if 'scalars' in load and self._scalarsWidget:
        self._scalarsWidget.load(load['scalars'])
    if 'species' in load and self._speciesWidget:
        self._speciesWidget.load(load['species'])


_InitializationWidget_computeFromBoundary_shown.__wrapped__ = InitializationWidget._computeFromBoundary
InitializationWidget._computeFromBoundary = _InitializationWidget_computeFromBoundary_shown


# ---- FF-0363 (2026-11-19): data() parsed every box, enabled or not, so a disabled box holding
# text that is not a number refused the save.  A box the person cannot type in (disabled, or not
# shown for this region) now carries the stored value, as initialization.page.save merges it
# (page_ops._merge_region); only the editable boxes are parsed from what they show.
def _InitializationWidget_data_editable(self):
    from foamflow.commands.initialization import page_ops
    texts = self._boxTexts()
    try:
        editable = page_ops._editable(self._rname, page_ops._checked_enabled())
        stored = page_rules.initial_values_read(coredb.CoreDB(), self._rname)
    except Exception:                           # noqa: BLE001 - no project open: the boxes as shown
        return _InitializationWidget_data_editable.__wrapped__(self)
    for key, on in editable.items():
        if not on and key in texts and stored.get(key) is not None:
            texts[key] = stored[key]
    return page_rules.initial_values_patch(self._rname, texts)


_InitializationWidget_data_editable.__wrapped__ = InitializationWidget.data
InitializationWidget.data = _InitializationWidget_data_editable


# ---- FF-0368 (2026-11-19): the additional vector fields of a section.  The table was shown on
# the section dialog's create page (load is not called there, so the FA-RG2-10 gate never ran)
# and its rows were dropped; on the edit page it was hidden.  A section now stores its own
# vectorFields (InitializationDB.setSectionVectorFields), so the table is shown wherever
# page_rules.vector_fields_shown says (multiphaseEuler), for the region and for a section, and a
# section's stored rows are loaded.  Re-bound at the tail: lines above are register-cited (FF-H712).
def _AdditionalFieldsWidget_showVectors(self, show: bool) -> None:
    for w in (self._vectorTable, self.findChild(QPushButton, 'addVectorField'),
              self.findChild(QPushButton, 'removeVectorField')):
        if w is not None:
            w.setVisible(show)


def _AdditionalFieldsWidget_init_vector_gate(self, rname, section=None):
    _AdditionalFieldsWidget_init_vector_gate.__wrapped__(self, rname, section)
    try:
        show = page_rules.vector_fields_shown(section, rname=rname)
    except Exception:                           # noqa: BLE001 - no project open: nothing to offer
        show = False
    _AdditionalFieldsWidget_showVectors(self, show)


def _AdditionalFieldsWidget_load_section_vectors(self):
    _AdditionalFieldsWidget_load_section_vectors.__wrapped__(self)
    show = page_rules.vector_fields_shown(self._section, rname=self._rname)
    if self._section is not None and show:
        vectors = InitializationDB.getVectorFields(self._rname, self._section)
        self._vectorTable.setRowCount(0)
        for name, value in vectors.items():
            self._addVectorRow(name, value)
        self._hadVectorFields = bool(vectors)
    _AdditionalFieldsWidget_showVectors(self, show)


_AdditionalFieldsWidget_init_vector_gate.__wrapped__ = AdditionalFieldsWidget.__init__
AdditionalFieldsWidget.__init__ = _AdditionalFieldsWidget_init_vector_gate
_AdditionalFieldsWidget_load_section_vectors.__wrapped__ = AdditionalFieldsWidget.load
AdditionalFieldsWidget.load = _AdditionalFieldsWidget_load_section_vectors


def _AdditionalFieldsWidget_validate_nameless(self):
    """FF-0364: a row with no name was left out by scalarFields / vectorFields
    and so silently dropped. It is now refused with the reason and what to
    enter (page_rules.nameless_field_message); a row whose cells are all empty
    counts too, since it would be dropped the same way."""
    for kind, table in (('scalar', self._scalarTable), ('vector', self._vectorTable)):
        for row in range(table.rowCount()):
            if not self._itemText(table, row, 0):
                return False, page_rules.nameless_field_message(kind, row + 1)
    return _AdditionalFieldsWidget_validate_nameless.__wrapped__(self)


_AdditionalFieldsWidget_validate_nameless.__wrapped__ = AdditionalFieldsWidget.validate
AdditionalFieldsWidget.validate = _AdditionalFieldsWidget_validate_nameless


# ---- FF-H1365 (step OD B1, 2026-11-27): a free-stream boundary with the region started at another
# velocity diverges in its first steps; the v13 free-stream tutorials start at the free-stream value
# (incompressibleFluid/airFoil2D/0/U:18). The tab warns (initialization.free_stream_velocity.get) and offers
# one action that sets the initial velocity to it through initialization.free_stream_velocity.apply, the
# operation an API client calls (rules and cites: commands/initialization/free_stream.py). No default changes.
def _InitializationWidget_init_free_stream(self, rname: str):
    _InitializationWidget_init_free_stream.__wrapped__(self, rname)
    from PySide6.QtWidgets import QLabel
    from foamflow.commands.initialization import free_stream
    self._freeStreamWarning = QLabel(self)
    self._freeStreamWarning.setObjectName('freeStreamStartWarning')
    self._freeStreamWarning.setWordWrap(True)
    self._freeStreamWarning.setVisible(False)
    self._freeStreamApply = QPushButton(self.tr(free_stream.ACTION), self)
    self._freeStreamApply.setObjectName('setFreeStreamVelocity')
    self._freeStreamApply.setVisible(False)
    layout = self._ui.initialValuesLayout
    at = layout.indexOf(self._ui.velocity)
    layout.insertWidget(at, self._freeStreamApply)
    layout.insertWidget(at, self._freeStreamWarning)
    self._freeStreamApply.clicked.connect(self._applyFreeStreamVelocity)
    for box in (self._ui.xVelocity, self._ui.yVelocity, self._ui.zVelocity):
        box.editingFinished.connect(self._updateFreeStreamWarning)


def _InitializationWidget_updateFreeStreamWarning(self):
    text = ''
    if coredb.loaded():
        from foamflow.commands import session
        from foamflow.commands.errors import CommandError
        texts = self._boxTexts()
        values = {k: texts[k] for k in ('x_velocity', 'y_velocity', 'z_velocity')}
        try:
            text = session().call('initialization.free_stream_velocity.get',
                                  {'region': self._rname, 'values': values})['warning']
        except CommandError:
            text = ''
    self._freeStreamWarning.setText(text)
    self._freeStreamWarning.setVisible(bool(text))
    self._freeStreamApply.setVisible(bool(text))


def _InitializationWidget_applyFreeStreamVelocity(self):
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    try:
        got = session().call('initialization.free_stream_velocity.apply', {'region': self._rname})
    except CommandError as exc:
        QMessageBox.information(self, self.tr('Input Error'), _commandRefusal(exc))
        return
    values = got['applied']['values']
    self._ui.xVelocity.setText(values['x_velocity'])
    self._ui.yVelocity.setText(values['y_velocity'])
    self._ui.zVelocity.setText(values['z_velocity'])
    self._updateFreeStreamWarning()


def _InitializationWidget_load_free_stream(self, *args, **kwargs):
    result = _InitializationWidget_load_free_stream.__wrapped__(self, *args, **kwargs)
    self._updateFreeStreamWarning()
    return result


_InitializationWidget_init_free_stream.__wrapped__ = InitializationWidget.__init__
InitializationWidget.__init__ = _InitializationWidget_init_free_stream
_InitializationWidget_load_free_stream.__wrapped__ = InitializationWidget.load
InitializationWidget.load = _InitializationWidget_load_free_stream
InitializationWidget._updateFreeStreamWarning = _InitializationWidget_updateFreeStreamWarning
InitializationWidget._applyFreeStreamVelocity = _InitializationWidget_applyFreeStreamVelocity


def _InitializationWidget_computeFromBoundary_free_stream(self, bcid: int):
    """"Compute from" fills the velocity boxes with setText (no editingFinished): the warning follows."""
    result = _InitializationWidget_computeFromBoundary_free_stream.__wrapped__(self, bcid)
    self._updateFreeStreamWarning()
    return result


_InitializationWidget_computeFromBoundary_free_stream.__wrapped__ = InitializationWidget._computeFromBoundary
InitializationWidget._computeFromBoundary = _InitializationWidget_computeFromBoundary_free_stream

# --------------------------------------------------------------------------- #
# GW.6 lane A (2026-12-07, widget decision pages_solution/03_initialization,
# owner approved), per-region part: Compute from first with a placeholder; a
# Flow group (Velocity X / Y / Z on one row, Pressure, Temperature) replacing
# the Velocity box and the three-level nesting; one aligned Turbulence list
# with the explicit k / epsilon / omega / nuTilda / nut in a collapsible
# "Explicit values (blank = derived)"; transition and Reynolds-stress rows
# hidden, not greyed, when the model does not use them (the same enabled state
# load sets); the two alternative sources in one collapsed "Start From
# Another Solution"; "Advanced > Sections" as a collapsed "Local Sections".
# Widgets are only moved: objectNames, fields, loads and saves are unchanged.
# --------------------------------------------------------------------------- #
_GW6_TURB_FIELD_WIDTH = 140      # UI-F-008: the long solved values keep 140 px


def _gw6Form(widget):
    from PySide6.QtWidgets import QFormLayout
    layout = widget.layout()
    return layout if isinstance(layout, QFormLayout) else None


def _gw6MoveRow(src, dst, field, label=None):
    """Move the row of ``field`` from form ``src`` to form ``dst``, keeping
    its label (or using ``label``) and its visibility."""
    visible = src.isRowVisible(field)
    old = src.labelForField(field)
    src.takeRow(field)
    if label is not None and old is not None:
        old.hide()
        old = label
    if old is not None:
        dst.addRow(old, field)
    else:
        dst.addRow(field)
    dst.setRowVisible(field, visible)


def _gw6InUse(widget) -> bool:
    """Does a collapsed source hold a value (a typed path / a ticked group)?"""
    from PySide6.QtWidgets import QGroupBox, QLineEdit
    if isinstance(widget, QGroupBox) and widget.isCheckable() and widget.isChecked():
        return True
    return any(e.text().strip() for e in widget.findChildren(QLineEdit) if e.isEnabled())


def _gw6SeedShown(leaf) -> bool:
    """The seed gate of _InitializationWidget_load_with_seed_gate, for the
    rows that now sit in the Explicit values form."""
    try:
        from foamflow.openfoam.v13.turbulence_registry import TurbulenceRegistry
        model = TurbulenceRegistry.instance().get_model(TurbulenceModelsDB.getModelKey())
    except Exception:
        model = None
    return model is None or _DIRECT_SEED_FIELD.get(leaf) in model.required_fields


def _regroupInitializationWidgetGW6(self):
    from PySide6.QtWidgets import QFormLayout, QLabel, QWidget
    from foamflow.view.widgets.collapsible_group import CollapsibleGroup
    ui = self._ui

    # -- Compute from: first per-region row, with a placeholder
    ui.computeFrom.setPlaceholderText(self.tr('Choose a boundary (optional)'))

    # -- Flow: the Velocity box becomes Flow (Velocity on one row, Pressure, Temperature)
    flow = _gw6Form(ui.velocity)
    props = _gw6Form(ui.properties)
    solid = ui.velocity.isHidden()
    vectorRow = QWidget(ui.velocity)
    vectorRow.setObjectName('gw6VelocityRow')
    row = QHBoxLayout(vectorRow)
    row.setContentsMargins(0, 0, 0, 0)
    for axis, edit, label in (('X', ui.xVelocity, ui.label_2), ('Y', ui.yVelocity, ui.label_3),
                              ('Z', ui.zVelocity, ui.label_4)):
        flow.takeRow(edit)
        label.hide()
        caption = QLabel(axis, vectorRow)
        caption.setBuddy(edit)
        edit.setMinimumWidth(0)
        edit.setToolTip(self.tr('{0}-Velocity (m/s)').format(axis))
        row.addWidget(caption)
        row.addWidget(edit, 1)
    flow.addRow(self.tr('Velocity (m/s)'), vectorRow)
    for field in (ui.pressure, ui.temperature):
        _gw6MoveRow(props, flow, field)
    ui.velocity.setTitle(self.tr('Flow'))
    ui.properties.hide()
    if solid:      # a solid region: no velocity, no pressure row; Temperature stays
        ui.velocity.show()
        flow.setRowVisible(vectorRow, False)
    self._gw6VelocityRow = vectorRow

    # -- Turbulence: one aligned list; explicit seeds in a collapsible sub-section
    turb = _gw6Form(ui.turbulence)
    turb.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
    turb.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
    for field in (ui.scaleOfVelocity, ui.turbulentIntensity, ui.turbulentViscosityRatio, ui.intermittency,
                  ui.momentumThicknessRe, ui.reynoldsStress):
        field.setMinimumWidth(_GW6_TURB_FIELD_WIDTH)
        field.setMaximumWidth(_GW6_TURB_FIELD_WIDTH)
        label = turb.labelForField(field)
        if isinstance(label, QLabel):
            label.setWordWrap(True)
    explicit = CollapsibleGroup(self.tr('Explicit values (blank = derived)'), 'gw6ExplicitSeeds', ui.turbulence)
    body = QWidget(explicit)
    seeds = QFormLayout(body)
    seeds.setContentsMargins(0, 0, 0, 0)
    seeds.setRowWrapPolicy(QFormLayout.RowWrapPolicy.DontWrapRows)
    seeds.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.FieldsStayAtSizeHint)
    for leaf, edit in self._directSeedEdits.items():
        _gw6MoveRow(turb, seeds, edit)
        edit.setMinimumWidth(_GW6_TURB_FIELD_WIDTH - 16)
        edit.setMaximumWidth(_GW6_TURB_FIELD_WIDTH - 16)
    explicit.setBodyWidget(body)
    turb.addRow(explicit)
    self._gw6Seeds = seeds
    self._gw6Explicit = explicit

    # -- Start From Another Solution: both sources, collapsed
    another = CollapsibleGroup(self.tr('Start From Another Solution'), 'gw6StartFromAnother',
                               ui.scrollAreaWidgetContents)
    for w in (self._importedFieldsWidget, self._mapFieldsWidget):
        ui.initialValuesLayout.removeWidget(w)
        another.setBodyWidget(w)
    column = ui.verticalLayout_5
    column.insertWidget(column.indexOf(ui.initialValues) + 1, another)
    self._gw6Another = another

    # -- Local Sections (was Advanced > Sections), collapsed
    advanced = ui.advanced
    advanced.setTitle('')
    advanced.setFlat(True)
    advanced.setStyleSheet('QGroupBox#advanced { border: 0; margin-top: 0; padding: 0; }')
    ui.verticalLayout_2.removeWidget(ui.sections)
    ui.sections.setTitle('')
    local = CollapsibleGroup(self.tr('Local Sections'), 'gw6LocalSections', advanced)
    local.setBodyWidget(ui.sections)
    ui.verticalLayout_2.addWidget(local)
    self._gw6LocalSections = local


def _gw6AfterLoad(self):
    ui = self._ui
    turb = _gw6Form(ui.turbulence)
    # transition / Reynolds-stress rows: hidden, not greyed (load sets the enabled state from the model)
    for field in (ui.intermittency, ui.momentumThicknessRe, ui.reynoldsStress):
        turb.setRowVisible(field, field.isEnabled())
    anySeed = False
    for leaf, edit in self._directSeedEdits.items():
        shown = _gw6SeedShown(leaf)
        self._gw6Seeds.setRowVisible(edit, shown)
        anySeed = anySeed or shown
    self._gw6Explicit.setVisible(anySeed)
    # a section that holds a value opens, so nothing configured is out of sight
    if any(e.text().strip() for e in self._directSeedEdits.values()):
        self._gw6Explicit.setCollapsed(False)
    if any(_gw6InUse(w) for w in (self._importedFieldsWidget, self._mapFieldsWidget)):
        self._gw6Another.setCollapsed(False)
    if self._rows:
        self._gw6LocalSections.setCollapsed(False)


_InitializationWidget_init_before_gw6 = InitializationWidget.__init__


def _InitializationWidget_init_gw6(self, rname: str):
    _InitializationWidget_init_before_gw6(self, rname)
    _regroupInitializationWidgetGW6(self)


_InitializationWidget_init_gw6.__wrapped__ = _InitializationWidget_init_before_gw6
InitializationWidget.__init__ = _InitializationWidget_init_gw6

_InitializationWidget_load_before_gw6 = InitializationWidget.load


def _InitializationWidget_load_gw6(self, *args, **kwargs):
    result = _InitializationWidget_load_before_gw6(self, *args, **kwargs)
    if hasattr(self, '_gw6Seeds'):
        _gw6AfterLoad(self)
    return result


_InitializationWidget_load_gw6.__wrapped__ = _InitializationWidget_load_before_gw6
InitializationWidget.load = _InitializationWidget_load_gw6

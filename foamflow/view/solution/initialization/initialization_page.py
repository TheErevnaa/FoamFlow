#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

logger = logging.getLogger(__name__)

import qasync

from PySide6.QtWidgets import QMessageBox

from foamflow.services.region.region_service import RegionService
from foamflow_core.exception import CanceledException
from widgets.async_message_box import AsyncMessageBox
from widgets.progress_dialog import ProgressDialog

from foamflow.app import app
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.project import Project
from foamflow.coredb.region_db import DEFAULT_REGION_NAME, RegionDB
from foamflow.openfoam.solver import SolverNotFound
from foamflow.view.widgets.content_page import ContentPage
from .initialization_page_ui import Ui_InitializationPage
from .initialization_widget import InitializationWidget
from .active_field_summary_widget import ActiveFieldSummaryWidget


class InitializationPage(ContentPage):
    def __init__(self, parent):
        super().__init__(parent)
        self._ui = Ui_InitializationPage()
        self._ui.setupUi(self)

        self._sectionActors = {}
        self._dbConfigCount = None

        # Active Field Set summary panel (Phase B) — inserted between
        # the tab widget and the Initialize button row.
        self._activeFieldWidget = ActiveFieldSummaryWidget(self)
        layout = self.layout()  # QVBoxLayout from ui file
        # tabWidget is at index 2; widget_5 (Initialize row) at index 3
        layout.insertWidget(3, self._activeFieldWidget)

        # Initialization method sits ABOVE the value tabs: it decides how the
        # starting field is produced, and the tabs are its inputs either way.
        self._buildInitializationMethod()
        layout.insertWidget(2, self._methodGroup)

        self._connectSignalsSlots()
        self._updateEnabled()
        self._load()

    def _buildInitializationMethod(self):
        """Standard vs Hybrid (potential flow), with Hybrid's own options.

        potentialFoam solves a velocity potential and writes a divergence-free
        starting U/phi. cavitatingBullet and ballValve both do this before the
        solver runs and the GUI had no way to ask for it, so those cases started
        from uniform (0 0 0) instead.
        """
        from PySide6.QtWidgets import (QCheckBox, QComboBox, QFormLayout,
                                       QGroupBox, QLabel, QRadioButton,
                                       QVBoxLayout, QWidget)
        self._methodGroup = QGroupBox(self.tr('Initialization Method'), self)
        self._methodGroup.setObjectName('initializationMethodGroup')
        outer = QVBoxLayout(self._methodGroup)

        self._methodStandard = QRadioButton(self.tr('Standard'), self)
        self._methodStandard.setObjectName('initMethodStandard')
        self._methodStandard.setToolTip(self.tr(
            'Start from the values set below, with any region sections applied.'))
        self._methodHybrid = QRadioButton(
            self.tr('Hybrid (potential flow)'), self)
        self._methodHybrid.setObjectName('initMethodHybrid')
        self._methodHybrid.setToolTip(self.tr(
            'Solve a velocity potential for a divergence-free starting '
            'velocity. Every other field still comes from the values below.'))
        self._methodStandard.setChecked(True)
        outer.addWidget(self._methodStandard)
        outer.addWidget(self._methodHybrid)

        self._pfOptions = QWidget(self)
        self._pfOptions.setObjectName('potentialFlowOptions')
        form = QFormLayout(self._pfOptions)
        form.setContentsMargins(24, 0, 0, 0)

        self._pfPressureField = QComboBox(self)
        self._pfPressureField.setObjectName('potentialFlowPressureField')
        self._pfPressureField.addItem(self.tr('p — static pressure'), 'p')
        self._pfPressureField.addItem(self.tr('p_rgh — buoyant split'), 'p_rgh')
        self._pfPressureField.setToolTip(self.tr(
            'Which pressure field the potential solve reads (-pName). Buoyant '
            'and VoF cases use p_rgh.'))
        form.addRow(self.tr('Pressure field'), self._pfPressureField)

        from PySide6.QtWidgets import QSpinBox
        self._pfNonOrtho = QSpinBox(self)
        self._pfNonOrtho.setObjectName('potentialFlowNonOrthoCorrectors')
        self._pfNonOrtho.setRange(0, 100)
        self._pfNonOrtho.setValue(5)
        self._pfNonOrtho.setToolTip(self.tr(
            'Non-orthogonal correction passes in the potential solve. This is '
            'not an iteration count — the solve is a single elliptic solve.'))
        form.addRow(self.tr('Non-orthogonal correctors'), self._pfNonOrtho)

        self._pfWritePhi = QCheckBox(self)
        self._pfWritePhi.setObjectName('potentialFlowWritePhi')
        self._pfWritePhi.setToolTip(self.tr(
            'Also write the velocity potential field Phi (-writePhi). Off by '
            'default, matching the tutorials, which read Phi but never write it.'))
        form.addRow(self.tr('Write velocity potential Phi'), self._pfWritePhi)

        self._pfInitialiseUBCs = QCheckBox(self)
        self._pfInitialiseUBCs.setObjectName('potentialFlowInitialiseUBCs')
        self._pfInitialiseUBCs.setToolTip(self.tr(
            'Initialise the velocity boundary values from the potential '
            'solution as well as the internal field (-initialiseUBCs).'))
        form.addRow(self.tr('Initialise U boundaries'), self._pfInitialiseUBCs)

        self._pfWriteP = QCheckBox(self)
        self._pfWriteP.setObjectName('potentialFlowWriteP')
        self._pfWriteP.setToolTip(self.tr(
            'Also compute and write a pressure field (-writep). The Fluent '
            'hybrid initialisation does this; no OpenFOAM tutorial does, so it '
            'is off unless you ask for it.'))
        form.addRow(self.tr('Also write pressure'), self._pfWriteP)
        outer.addWidget(self._pfOptions)

        from foamflow.view.widgets.potential_patch_treatment_widget import (
            PotentialPatchTreatmentWidget)
        self._pfPatches = PotentialPatchTreatmentWidget('')
        self._pfPatches.setParent(self._pfOptions)
        form.addRow(self._pfPatches)

        self._hybridUnavailable = QLabel('', self)
        self._hybridUnavailable.setObjectName('hybridUnavailableNote')
        self._hybridUnavailable.setWordWrap(True)
        self._hybridUnavailable.setVisible(False)
        outer.addWidget(self._hybridUnavailable)

        self._methodHybrid.toggled.connect(self._updatePotentialFlowEnabled)

    def _updatePotentialFlowEnabled(self):
        """Hybrid's own options appear only when Hybrid is selected.

        The VALUE TABS stay visible either way — they are not Standard's
        options, they are the inputs both methods read.
        """
        # potentialFoam has no `-region` option, verified against the binary's
        # own option list, so it cannot be aimed at one region of a
        # multi-region case. Offering the choice and failing later would be
        # worse than not offering it.
        multi = len([r for r in coredb.CoreDB().getRegions() if r]) > 1
        if multi:
            self._methodHybrid.setEnabled(False)
            if self._methodHybrid.isChecked():
                self._methodStandard.setChecked(True)
            self._hybridUnavailable.setText(self.tr(
                'Hybrid initialisation is not available for multi-region '
                'cases: potentialFoam cannot be aimed at a single region.'))
            self._hybridUnavailable.setVisible(True)
        else:
            self._methodHybrid.setEnabled(True)
            self._hybridUnavailable.setVisible(False)
        self._pfOptions.setVisible(
            self._methodHybrid.isChecked() and not multi)

    def showEvent(self, ev):
        if not ev.spontaneous():
            self._updateEnabled()
            self._load()

        return super().showEvent(ev)

    def hideEvent(self, ev):
        if not ev.spontaneous():
            if app.window:
                view = app.renderingView
                for actor in self._sectionActors.values():
                    if actor:
                        view.removeActor(actor)

                view.refresh()
                self._sectionActors = {}

        return super().hideEvent(ev)

    def clear(self):
        for i in range(self._ui.tabWidget.count()):
            widget: InitializationWidget = self._ui.tabWidget.widget(0)
            self._ui.tabWidget.removeTab(0)
            widget.close()

    @qasync.asyncSlot()
    async def save(self):
        #
        # Validation check for parameters
        #
        for i in range(self._ui.tabWidget.count()):
            widget: InitializationWidget = self._ui.tabWidget.widget(i)
            valid, msg = widget.validate()
            if not valid:
                await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
                return False

        writer = CoreDBWriter()
        data = []

        # Potential-flow settings live per region under the region's
        # initialization block; written for every region tab so a multi-region
        # case cannot end up half-initialised.
        self._appendPotentialFlow(writer)

        try:
            for i in range(self._ui.tabWidget.count()):
                widget: InitializationWidget = self._ui.tabWidget.widget(i)
                if not await widget.appendToWriter(writer):
                    return False

                patch = widget.data()
                if patch is not None:
                    data.append(widget.data())

            RegionService.updateInitialization(data, writer)
        except ValueError as e:
            await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
            return False

        return True

    def checkToQuit(self):
        if coredb.CoreDB().configCount != self._dbConfigCount:
            confirm = QMessageBox.question(
                self, self.tr("Changed Not Applied"),
                self.tr(
                    'Initialization configuration has changed but "Initialization" button was not clicked. Proceed?'),
                defaultButton=QMessageBox.StandardButton.No)

            if confirm == QMessageBox.StandardButton.No:
                return False

        return True

    def _connectSignalsSlots(self):
        Project.instance().solverStatusChanged.connect(self._updateEnabled)

        self._ui.initialize.clicked.connect(self._initialize)

        # Phase C: row-click navigation from Active Field Set → scroll to panel
        self._activeFieldWidget.fieldNavigationRequested.connect(self._navigateToField)

    _PF_XPATH = '/initialization/potentialFlow'

    def _potentialFlowRegions(self):
        regions = coredb.CoreDB().getRegions()
        return regions if regions else ['']

    def _loadPotentialFlow(self):
        """Read the first region's settings — the group is a per-case choice."""
        db = coredb.CoreDB()
        for rname in self._potentialFlowRegions():
            base = RegionDB.getXPath(rname) + self._PF_XPATH
            try:
                hybrid = db.getValue(base + '/enabled') == 'true'
                self._methodHybrid.setChecked(hybrid)
                self._methodStandard.setChecked(not hybrid)
                idx = self._pfPressureField.findData(
                    db.getValue(base + '/pressureField'))
                self._pfPressureField.setCurrentIndex(max(0, idx))
                self._pfNonOrtho.setValue(
                    int(float(db.getValue(base + '/nNonOrthogonalCorrectors') or 5)))
                self._pfWritePhi.setChecked(db.getValue(base + '/writePhi') == 'true')
                self._pfInitialiseUBCs.setChecked(
                    db.getValue(base + '/initialiseUBCs') == 'true')
                self._pfWriteP.setChecked(db.getValue(base + '/writeP') == 'true')
            except LookupError:
                # A project saved before this block existed has no element, and
                # Standard is what it was doing.
                self._methodStandard.setChecked(True)
                self._pfNonOrtho.setValue(5)
            self._pfPatches.rebuild(rname)
            self._pfPatches.load()
            break
        self._updatePotentialFlowEnabled()

    def _appendPotentialFlow(self, writer):
        db = coredb.CoreDB()
        for rname in self._potentialFlowRegions():
            base = RegionDB.getXPath(rname) + self._PF_XPATH
            if not db.exists(base):
                # minOccurs=0, so the subtree may not exist yet. Create it with
                # its values rather than empty: an empty <enabled/> fails the
                # boolean facet and rolls the whole save back.
                parent = RegionDB.getXPath(rname) + '/initialization'
                if db.exists(parent):
                    # Through the WRITER, not the DB directly: a bare
                    # db.addElementFromString here is outside the page's
                    # transaction and raises RuntimeError in production
                    # (@require_transaction). writer.addElement takes the
                    # element as a STRING despite its name — it forwards to
                    # addElementFromString — so do NOT pre-parse it.
                    writer.addElement(parent, (
                        '<potentialFlow xmlns="https://foamflow.org">'
                        '<enabled>%s</enabled>'
                        '<pressureField>%s</pressureField>'
                        '<nNonOrthogonalCorrectors>%s</nNonOrthogonalCorrectors>'
                        '<writePhi>%s</writePhi>'
                        '<initialiseUBCs>%s</initialiseUBCs>'
                        '<writeP>%s</writeP>'
                        '</potentialFlow>' % (
                            'true' if self._methodHybrid.isChecked() else 'false',
                            self._pfPressureField.currentData() or 'p',
                            str(self._pfNonOrtho.value()),
                            'true' if self._pfWritePhi.isChecked() else 'false',
                            'true' if self._pfInitialiseUBCs.isChecked() else 'false',
                            'true' if self._pfWriteP.isChecked() else 'false')),
                                       self.tr('Potential Flow Initialisation'))
                continue
            writer.append(base + '/enabled',
                          'true' if self._methodHybrid.isChecked() else 'false',
                          self.tr('Potential Flow Initialisation'))
            writer.append(base + '/pressureField',
                          self._pfPressureField.currentData() or 'p',
                          self.tr('Pressure Field'))
            writer.append(base + '/nNonOrthogonalCorrectors',
                          str(self._pfNonOrtho.value()),
                          self.tr('Non-orthogonal correctors'))
            writer.append(base + '/writePhi',
                          'true' if self._pfWritePhi.isChecked() else 'false',
                          self.tr('Write Phi'))
            writer.append(base + '/initialiseUBCs',
                          'true' if self._pfInitialiseUBCs.isChecked() else 'false',
                          self.tr('Initialise U Boundary Conditions'))
            writer.append(base + '/writeP',
                          'true' if self._pfWriteP.isChecked() else 'false',
                          self.tr('Write P'))

        # LAST: patchTreatments hangs off potentialFlow, which the branch above
        # may only be creating now. Writer items apply in order, so the parent
        # has to be queued before the child.
        self._pfPatches.appendToWriter(writer, db)

    def _load(self):
        # QTabWidget.clear() removes the tabs but does NOT delete their widgets:
        # each stays alive in this page's child tree. Every visit to the page
        # therefore leaked a whole InitializationWidget, and findChild() -- which
        # walks children in insertion order -- kept returning the OLDEST, dead
        # one. Anything driving this page by object name (an automated test, a
        # screen reader, our own widget harness) edited a widget that was no
        # longer displayed and whose values were never saved.
        #
        # setParent(None) detaches immediately so lookups cannot see them;
        # deleteLater() frees them once the event loop unwinds.
        for index in reversed(range(self._ui.tabWidget.count())):
            stale = self._ui.tabWidget.widget(index)
            self._ui.tabWidget.removeTab(index)
            if stale is not None:
                stale.setParent(None)
                stale.deleteLater()
        self._ui.tabWidget.clear()

        regions = coredb.CoreDB().getRegions()
        if len(regions) == 1 and not regions[0]:
            widget = InitializationWidget('')
            widget.displayChecked.connect(self._showSectionActor)
            widget.displayUnchecked.connect(self._hideSectionActor)
            self._ui.tabWidget.addTab(widget, DEFAULT_REGION_NAME)
            widget.load()
        else:
            for rname in regions:
                widget = InitializationWidget(rname)
                widget.displayChecked.connect(self._showSectionActor)
                widget.displayUnchecked.connect(self._hideSectionActor)
                self._ui.tabWidget.addTab(widget, rname)
                widget.load()

        self._loadPotentialFlow()

        self._dbConfigCount = coredb.CoreDB().configCount

        # Refresh Active Field Set summary after tabs are rebuilt
        self._refreshActiveFieldSummary()

    def _refreshActiveFieldSummary(self):
        """Populate the Active Field Set summary widget from the adapter resolver."""
        try:
            from foamflow.openfoam.v13.case_spec import CaseSpec
            from foamflow.openfoam.v13.adapters import get_adapter
            from foamflow.openfoam.v13.active_field_resolver import ActiveFieldResolver

            spec = CaseSpec.from_db()
            adapter = get_adapter(spec.physics_family)
            if not adapter:
                self._activeFieldWidget.clear()
                return

            resolver = ActiveFieldResolver(adapter, spec)

            # Use current-tab region; fall back to first region
            current_idx = self._ui.tabWidget.currentIndex()
            if current_idx >= 0:
                current_widget: InitializationWidget = self._ui.tabWidget.widget(current_idx)
                rname = getattr(current_widget, '_rname', '')
            else:
                regions = coredb.CoreDB().getRegions()
                rname = regions[0] if regions else ''

            resolved = resolver.resolve(rname)
            status = resolver.status_summary(rname)
            self._activeFieldWidget.populate(resolved, status)
            self._activeFieldWidget.setVisible(True)
        except Exception:
            logger.exception('Failed to refresh active field summary')
            self._activeFieldWidget.clear()
            self._activeFieldWidget.setVisible(False)

    def _updateEnabled(self):
        if WorkflowAPIFacade.instance().is_solver_active():
            self._ui.initialize.setEnabled(False)
            return

        try:
            from foamflow.openfoam.solver import findSolver
            from foamflow.openfoam.capability_registry import CapabilityRegistry, ImplementationLevel
            from foamflow.openfoam.v13.case_spec import CaseSpec
            from foamflow.openfoam.v13.adapters import get_adapter

            solver_cmd = findSolver()
            family_info = CapabilityRegistry.instance().get_family(solver_cmd.physics_family)
            if family_info and isinstance(family_info.status, ImplementationLevel):
                disallowed = (ImplementationLevel.L0_MISSING,
                              ImplementationLevel.L1_CATALOG_NEEDED,
                              ImplementationLevel.L2_RESOLVER_CATALOG_PARTIAL,
                              ImplementationLevel.L3_GUI_REACHABLE_PARTIAL,
                              ImplementationLevel.B_BOGUS_OR_WRONG)
                if family_info.status in disallowed:
                    self._ui.initialize.setEnabled(False)
                    return

                spec = CaseSpec.from_db()
                adapter = get_adapter(spec.physics_family)
                if adapter:
                    errors = adapter.validate(spec)
                    if errors:
                        self._ui.initialize.setEnabled(False)
                        return
            self._ui.initialize.setEnabled(True)
        except Exception:
            logger.exception('Failed to determine solver capability for initialization')
            self._ui.initialize.setEnabled(False)

    @qasync.asyncSlot()
    async def _initialize(self):
        if not await self.save():
            return

        confirm = await AsyncMessageBox().question(self, self.tr("Initialization"), self.tr("All saved data will be deleted. OK?"))
        if confirm == QMessageBox.StandardButton.Yes:
            progressDialog = ProgressDialog(self, self.tr('Case Initialization'))
            WorkflowAPIFacade.instance().progress.connect(progressDialog.setLabelText)
            progressDialog.open()

            try:
                await WorkflowAPIFacade.instance().initialize_case()
                progressDialog.finish(self.tr('Initialization Completed'))
                self._dbConfigCount = coredb.CoreDB().configCount
            except PermissionError:
                progressDialog.finish('Permission error')
            except SolverNotFound as e:
                progressDialog.finish(self.tr('Case generating fail. - ') + str(e))
            except CanceledException:
                progressDialog.finish(self.tr('Calculation cancelled'))
            except RuntimeError as r:
                progressDialog.finish(str(r))
            finally:
                WorkflowAPIFacade.instance().progress.disconnect(progressDialog.setLabelText)


    def _showSectionActor(self, section):
        view = app.renderingView

        self._sectionActors[section.key] = section.actor()
        view.addActor(section.actor())
        view.refresh()

    def _hideSectionActor(self, section):
        view = app.renderingView

        if section.key in self._sectionActors and self._sectionActors[section.key]:
            self._sectionActors[section.key] = None
            view.removeActor(section.actor())
            view.refresh()

    # ------------------------------------------------------------------
    # Phase C: Active Field Set row-click navigation
    # ------------------------------------------------------------------

    def _navigateToField(self, canonical_name: str) -> None:
        """Scroll the current InitializationWidget tab to the relevant panel."""
        current_idx = self._ui.tabWidget.currentIndex()
        if current_idx < 0:
            return
        current_widget: InitializationWidget = self._ui.tabWidget.widget(current_idx)
        if current_widget and hasattr(current_widget, 'scrollToField'):
            base = canonical_name.split('.')[0]
            current_widget.scrollToField(base)

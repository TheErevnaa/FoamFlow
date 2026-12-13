#!/usr/bin/env python
# -*- coding: utf-8 -*-

import logging

logger = logging.getLogger(__name__)


_NO_PLAIN_U_MODULES = {'multiphaseEuler', 'incompressibleDenseParticleFluid',
                       'solid', 'solidDisplacement'}


def _hybridUnsupportedModule() -> bool:
    """FA-A81-1: the case's solver module writes no plain U for potentialFoam."""
    try:
        from foamflow.openfoam.solver import findSolver
        return (getattr(findSolver(), 'solver_module', '') or '') in _NO_PLAIN_U_MODULES
    except Exception:
        return False

import qasync

from PySide6.QtWidgets import QMessageBox

from foamflow.commands.initialization import page_rules
from foamflow_core.exception import CanceledException
from widgets.async_message_box import AsyncMessageBox
from widgets.progress_dialog import ProgressDialog

from foamflow.app import app
from foamflow.services.workflow_api_facade import WorkflowAPIFacade
from foamflow.coredb import coredb
from foamflow.commands.shell import host as command_host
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

        self._buildOutOfDateNotice()  # D9 FA-A80-11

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
        from PySide6.QtWidgets import (QCheckBox, QFormLayout,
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
            'velocity. It replaces the interior velocity (the value below, '
            'U sections, a mapped U); the U boundary values drive it. Every '
            'other field still comes from the values below.'))
        self._methodStandard.setChecked(True)
        outer.addWidget(self._methodStandard)
        outer.addWidget(self._methodHybrid)

        self._pfOptions = QWidget(self)
        self._pfOptions.setObjectName('potentialFlowOptions')
        form = QFormLayout(self._pfOptions)
        form.setContentsMargins(24, 0, 0, 0)
        # FA-A81-3: potentialFoam zeroes U and rebuilds it from the potential
        # flux (createFields.H:15-28, potentialFoam.C:125).
        _uNote = QLabel(self.tr(
            'The potential solve replaces the interior velocity: the velocity '
            'value below, U sections and a mapped U interior are not used. Only '
            'the U boundary values drive it.'), self._pfOptions)
        _uNote.setObjectName('potentialFlowVelocityNote')
        _uNote.setWordWrap(True)
        form.addRow(_uNote)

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
        self._pfForm = form

        self._pfInitialiseUBCs = QCheckBox(self)
        self._pfInitialiseUBCs.setObjectName('potentialFlowInitialiseUBCs')
        self._pfInitialiseUBCs.setToolTip(self.tr(
            'Initialize the velocity boundary values from the potential '
            'solution as well as the internal field (-initialiseUBCs).'))
        form.addRow(self.tr('Initialize U boundaries'), self._pfInitialiseUBCs)

        self._pfWriteP = QCheckBox(self)
        self._pfWriteP.setObjectName('potentialFlowWriteP')
        self._pfWriteP.setToolTip(self.tr(
            'Also compute and write a pressure field (-writep). A hybrid '
            'initialization may do this; no OpenFOAM tutorial does, so it '
            'is off unless you ask for it.'))
        self._pfWritePLabel = QLabel(self.tr('Also write pressure'), self)
        form.addRow(self._pfWritePLabel, self._pfWriteP)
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
        # FA-A81-1: potentialFoam reads the plain U of one fluid; these
        # modules write U.<phase> or no U, so Hybrid is not offered.
        noU = not multi and _hybridUnsupportedModule()
        self._methodHybrid.setVisible(not noU)
        if noU:
            self._methodHybrid.setEnabled(False)
            if self._methodHybrid.isChecked():
                self._methodStandard.setChecked(True)
            self._hybridUnavailable.setVisible(False)
        elif multi:
            self._methodHybrid.setEnabled(False)
            if self._methodHybrid.isChecked():
                self._methodStandard.setChecked(True)
            self._hybridUnavailable.setText(self.tr(
                'Hybrid initialization is not available for multi-region '
                'cases: potentialFoam cannot be aimed at a single region.'))
            self._hybridUnavailable.setVisible(True)
        else:
            self._methodHybrid.setEnabled(True)
            self._hybridUnavailable.setVisible(False)
        self._pfOptions.setVisible(
            self._methodHybrid.isChecked() and not multi and not noU)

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

        writer = page_rules.new_writer()
        data = []

        # Potential-flow settings live per region under the region's
        # initialization block; written for every region tab so a multi-region
        # case cannot end up half-initialised.
        self._appendPotentialFlowLocal(writer)
        self._appendAtmBoundaryLayerLocal(writer)

        try:
            for i in range(self._ui.tabWidget.count()):
                widget: InitializationWidget = self._ui.tabWidget.widget(i)
                if not await widget.appendToWriter(writer):
                    return False

                patch = widget.data()
                if patch is not None:
                    data.append(widget.data())

            page_rules.commit(data, writer)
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

    def _offerWritePhiWhereItCanWork(self):
        """FA-A81-5: -writePhi needs Phi and phi to coexist; on a case-insensitive
        folder it can only fail at run time, so it is not shown there."""
        from pathlib import Path
        from foamflow.openfoam.file_system import FileSystem
        from foamflow.openfoam.boundary_conditions.Phi import caseFilesystemIsCaseSensitive
        try:
            known = Path(FileSystem.caseRoot()).is_dir()
        except Exception:
            known = False
        visible = (not known) or caseFilesystemIsCaseSensitive()
        self._pfWritePhi.setVisible(visible)
        label = self._pfForm.labelForField(self._pfWritePhi)
        if label is not None:
            label.setVisible(visible)
        if not visible:
            self._pfWritePhi.setChecked(False)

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
                self._pfNonOrtho.setValue(
                    int(float(db.getValue(base + '/nNonOrthogonalCorrectors') or 5)))
                self._pfWritePhi.setChecked(db.getValue(base + '/writePhi') == 'true')
                self._pfInitialiseUBCs.setChecked(
                    db.getValue(base + '/initialiseUBCs') == 'true')
                self._pfWriteP.setChecked(db.getValue(base + '/writeP') == 'true')
                offerWriteP(self._pfWriteP, self._pfWritePLabel)  # FA-RL1-7
            except LookupError:
                # A project saved before this block existed has no element, and
                # Standard is what it was doing.
                self._methodStandard.setChecked(True)
                self._pfNonOrtho.setValue(5)
            self._pfPatches.rebuild(rname)
            self._pfPatches.load()
            break
        self._offerWritePhiWhereItCanWork()
        self._updatePotentialFlowEnabled()
        self._loadAtmBoundaryLayer()

    def _potentialFlowValues(self):
        """The Initialization Method controls as plain values."""
        return {'hybrid': self._methodHybrid.isChecked(),
                'non_orthogonal_correctors': self._pfNonOrtho.value(),
                'write_phi': self._pfWritePhi.isChecked(),
                'initialise_ubcs': self._pfInitialiseUBCs.isChecked(),
                'write_p': self._pfWriteP.isChecked()}

    def _potentialFlowPatchSteps(self, db):
        """The potential boundary per patch of the shown patch list
        (``commands/inputs/potential_patches.plan``). Automatic is '': nothing
        is written for it unless a row is stored, which then takes ''."""
        choices = {name: combo.currentData() or '' for name, combo in self._pfPatches._combos.items()}
        return page_rules.patch_steps(db, self._pfPatches._rname, choices)

    def _appendPotentialFlowLocal(self, writer):
        """A5-04: the potentialFlow block of every region that has one, or of
        every region when the controls differ from what an absent block means
        (a missing block is created with its values: an empty <enabled/> fails
        the boolean facet). The patch rows come LAST: they hang off the block.
        The steps are ``page_rules.potential_flow_steps``; this only queues
        them on the page's writer."""
        db = coredb.CoreDB()
        steps = page_rules.potential_flow_steps(db, self._potentialFlowValues(),
                                                self._potentialFlowPatchSteps(db))
        page_rules.apply_to_writer(writer, steps)

    def _attachSectionHost(self):
        """The section eyes, for the command initialization.section.display."""
        command_host.attach('initialization_sections', _SectionDisplayHost(self))

    def _displaySection(self, region, name, on):
        """Turn a section's eye on or off as a click on it does; a section that
        cannot be drawn (a cell zone with no mesh loaded) is refused instead of
        the page's information box.

        Returns ``{'region', 'name', 'shown'}``.
        """
        from foamflow.commands.errors import NotFound, PreconditionFailed
        tabs = self._ui.tabWidget
        widget = next((tabs.widget(i) for i in range(tabs.count()) if tabs.widget(i)._rname == region), None)
        if widget is None:
            raise NotFound(f'no region {region!r}', field='region')
        row = widget._rows.get(name)
        if row is None:
            raise NotFound(f'no section {name!r} in region {region!r}', field='name')
        if on and not row.isDisplayOn() and row.actor() is None and not app.cellZoneActorsLoaded():
            raise PreconditionFailed('No mesh loaded. Open or load a mesh first.', reason='no_mesh')
        if row.isDisplayOn() != bool(on):
            row.onClicked(False)
        return {'region': region, 'name': name, 'shown': row.isDisplayOn()}

    def _load(self):
        self._ensureAtmBoundaryLayer()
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
        self._attachSectionHost()
        self._dbConfigCount = coredb.CoreDB().configCount

        # Refresh Active Field Set summary after tabs are rebuilt
        self._refreshActiveFieldSummary()
        self._updateOutOfDateNotice()  # D9 FA-A80-11

    # D9 FA-A80-11: after a change that feeds the initial fields, say that
    # Initialize is needed. Nothing re-runs setFields / mapFields on its own.
    def _buildOutOfDateNotice(self):
        from PySide6.QtWidgets import QLabel
        self._outOfDateNotice = QLabel(self)
        self._outOfDateNotice.setObjectName('initializationOutOfDate')
        self._outOfDateNotice.setWordWrap(True)
        self._outOfDateNotice.setVisible(False)
        layout = self.layout()
        layout.insertWidget(layout.indexOf(self._ui.widget_5), self._outOfDateNotice)

    def _updateOutOfDateNotice(self):
        from foamflow.openfoam.file_system import FileSystem
        from foamflow.services import initialization_freshness
        try:
            stale = initialization_freshness.is_out_of_date(FileSystem.caseRoot())
        except Exception:
            logger.debug('initialisation freshness check failed', exc_info=True)
            stale = False
        self._outOfDateNotice.setText(initialization_freshness.notice() if stale else '')
        self._outOfDateNotice.setVisible(stale)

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
            from .init_diagnostics_panel import afterInitialize, beforeInitialize  # AK P302
            beforeInitialize(self)
            progressDialog = ProgressDialog(self, self.tr('Case Initialization'))
            WorkflowAPIFacade.instance().progress.connect(progressDialog.setLabelText)
            progressDialog.open()

            try:
                await page_rules.initialize_case(WorkflowAPIFacade.instance())
                progressDialog.finish(self.tr('Initialization Completed'))
                self._dbConfigCount = coredb.CoreDB().configCount
                afterInitialize(self)
                self._updateOutOfDateNotice()  # D9 FA-A80-11
            except PermissionError:
                progressDialog.finish('Permission error')
            except SolverNotFound as e:
                progressDialog.finish(self.tr('Case generating fail. - ') + str(e))
            except CanceledException:
                progressDialog.finish(self.tr('Calculation cancelled'))
            except RuntimeError as r:
                progressDialog.finish(str(r))
            except Exception as e:
                # A3-06: any other case-writer error must still close the modal
                # dialog (it has no button of its own while it runs).
                logger.exception('Case initialization failed')
                progressDialog.finish(self.tr('Initialization failed - ') + str(e))
            finally:
                WorkflowAPIFacade.instance().progress.disconnect(progressDialog.setLabelText)


    def _showSectionActor(self, section):
        view = app.renderingView

        if section.actor() is None and not app.cellZoneActorsLoaded():
            # A cell-zone section is drawn from the cell zone's mesh actor, and there is
            # none while no display mesh is loaded (its load was cancelled or failed).
            # Turn the eye back off and say why; the section itself is untouched.
            section.displayOff()
            QMessageBox.information(self, self.tr('Initialization'),
                                    self.tr('No mesh loaded. Open or load a mesh first.'))
            return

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

    # ------------------------------------------------------------------
    # GG-648: setAtmBoundaryLayer step (schema v65)
    # ------------------------------------------------------------------

    def _ensureAtmBoundaryLayer(self):
        """Build the setAtmBoundaryLayer group on first use (below the
        Initialization Method group), so the methods above keep their lines."""
        if getattr(self, '_ablGroup', None) is None:
            self._buildAtmBoundaryLayer()
            self.layout().insertWidget(3, self._ablGroup)

    def _buildAtmBoundaryLayer(self):
        """GG-648: the setAtmBoundaryLayer pre-processing step (schema v65).

        Initialises U, k and epsilon from the atmospheric boundary layer
        profile of the case's ABL inlet conditions before the sections are
        applied, as tutorials/fluid/stackPlume/Allrun does; the outlet patches
        listed get their ``value`` copied to freestreamValue (U) / inletValue
        (k, epsilon), the tutorial's copyEntry lines.
        """
        from PySide6.QtWidgets import QFormLayout, QGroupBox, QLineEdit
        self._ablGroup = QGroupBox(self.tr('Atmospheric Boundary Layer'), self)
        self._ablGroup.setObjectName('atmBoundaryLayerGroup')
        self._ablGroup.setCheckable(True)
        self._ablGroup.setChecked(False)
        self._ablGroup.setToolTip(self.tr(
            'Run setAtmBoundaryLayer before the solver: U, k and epsilon start '
            'from the ABL profile of the ABL inlet conditions (Reference Flow '
            'Speed, Reference Height, Surface Roughness Length, Flow Direction).'))
        form = QFormLayout(self._ablGroup)
        self._ablOutletPatches = QLineEdit(self)
        self._ablOutletPatches.setObjectName('atmBoundaryLayerOutletPatches')
        self._ablOutletPatches.setPlaceholderText(self.tr('e.g. outlet'))
        self._ablOutletPatches.setToolTip(self.tr(
            'Outlet patches (space separated) whose freestream / inletOutlet '
            'reference is set to the profile: the patch value is copied into '
            'freestreamValue (U) and inletValue (k, epsilon). Leave empty to '
            'keep the outlet reference as it is.'))
        form.addRow(self.tr('Outlet patches'), self._ablOutletPatches)

    _ABL_XPATH = '/initialization/atmBoundaryLayer'

    def _loadAtmBoundaryLayer(self):
        self._ensureAtmBoundaryLayer()
        from foamflow.openfoam.system.set_atm_boundary_layer import atmBoundaryLayerSettings
        for rname in self._potentialFlowRegions():
            s = atmBoundaryLayerSettings(rname)
            self._ablGroup.setChecked(s is not None)
            self._ablOutletPatches.setText(' '.join(s['outletPatches']) if s else '')
            break

    def _appendAtmBoundaryLayerLocal(self, writer):
        """GG-648: per region (``page_rules.atm_boundary_layer_steps``; an absent
        block already means off)."""
        self._ensureAtmBoundaryLayer()
        page_rules.apply_to_writer(writer, page_rules.atm_boundary_layer_steps(
            coredb.CoreDB(), self._ablGroup.isChecked(), self._ablOutletPatches.text()))


class _SectionDisplayHost:
    """The page's section eyes as the command layer sees them
    (``foamflow/commands/shell/host.py``): plain values in and out."""

    def __init__(self, page):
        self._page = page

    def alive(self):
        import shiboken6
        return shiboken6.isValid(self._page)

    def display(self, region='', name='', on=True):
        return self._page._displaySection(region, name, on)


def offerWriteP(check, label):
    """FA-RL1-7: show 'Also write pressure' only when the case's module
    reads the kinematic p that potentialFoam -writep writes
    (potentialFoam.C:146-189); otherwise hide it and clear it."""
    from foamflow.openfoam.boundary_conditions.Phi import writesKinematicP
    offered = writesKinematicP()
    check.setVisible(offered)
    label.setVisible(offered)
    if not offered:
        check.setChecked(False)


# ---- R-SOL (one code path, 2026-11-18): the page's save is initialization.page.save --------------
# One call with the Initialization Method, the ABL step and every region tab
# (InitializationWidget.saveValues), so the page writes in one transaction through the operation
# an API client calls. The tabs' checks and texts run first, as before. The old body is kept as
# InitializationPage._saveLocal (no project open only).
@qasync.asyncSlot()
async def _InitializationPage_save_routed(self):
    if not coredb.loaded():
        return await self._saveLocal.__wrapped__(self)
    tabs = [self._ui.tabWidget.widget(i) for i in range(self._ui.tabWidget.count())]
    for widget in tabs:
        valid, msg = widget.validate()
        if not valid:
            await AsyncMessageBox().warning(self, self.tr('Warning'), msg)
            return False
    try:
        # FF-0363: no pre-parse of every box here; initialization.page.save checks the editable
        # boxes (a disabled one keeps what is stored) and refuses with the same text.
        regions = {widget._rname: widget.saveValues() for widget in tabs}
    except ValueError as e:
        await AsyncMessageBox().information(self, self.tr('Input Error'), str(e))
        return False
    pf = dict(self._potentialFlowValues(),
              patches={name: combo.currentData() or '' for name, combo in self._pfPatches._combos.items()})
    self._ensureAtmBoundaryLayer()
    abl = {'enabled': self._ablGroup.isChecked(), 'outlet_patches': self._ablOutletPatches.text()}
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    from .initialization_widget import _commandRefusal
    try:
        session().call('initialization.page.save', {'potential_flow': pf, 'atm_boundary_layer': abl,
                                                    'regions': regions})
    except CommandError as exc:
        await AsyncMessageBox().information(self, self.tr('Input Error'), _commandRefusal(exc))
        return False
    return True


InitializationPage._saveLocal = InitializationPage.save
InitializationPage.save = InitializationPage._InitializationPage_save_routed = _InitializationPage_save_routed

# R-SOL: the two queuers of the old save body (InitializationPage._saveLocal, no project open only);
# with a project open initialization.page.save writes potential flow and the ABL.
InitializationPage._appendPotentialFlow = InitializationPage._appendPotentialFlowLocal
InitializationPage._appendAtmBoundaryLayer = InitializationPage._appendAtmBoundaryLayerLocal


# FF-0366 (2026-11-19): 'Also write pressure' was withdrawn (FA-RL1-7) only inside the load's try,
# so a project with no stored potentialFlow block showed it where the solver module does not read
# the kinematic p.  The offer now follows the module after every load (page_ops mirrors it in
# initialization.page.get).  Wrapped here so the register-cited line 322 stays where it is.
def _InitializationPage_loadPotentialFlow_offered(self):
    result = _InitializationPage_loadPotentialFlow_offered.__wrapped__(self)
    offerWriteP(self._pfWriteP, self._pfWritePLabel)
    return result


_InitializationPage_loadPotentialFlow_offered.__wrapped__ = InitializationPage._loadPotentialFlow
InitializationPage._loadPotentialFlow = _InitializationPage_loadPotentialFlow_offered

# --------------------------------------------------------------------------- #
# GW.6 lane A (2026-12-07, widget decision pages_solution/03_initialization,
# owner approved), page part: the Initialization Method stays first (its
# potential-flow options already show only for Hybrid); the region tabs sit
# right under it (tab bar on top); Atmospheric Boundary Layer moves to the
# end, collapsed, above the Active Field Set line and Initialize.
# --------------------------------------------------------------------------- #
def _regroupInitializationPageGW6(self):
    from PySide6.QtWidgets import QTabWidget
    from foamflow.view.widgets.collapsible_group import CollapsibleGroup
    layout = self.layout()
    self._ui.tabWidget.setTabPosition(QTabWidget.TabPosition.North)
    self._ensureAtmBoundaryLayer()
    abl = self._ablGroup
    layout.removeWidget(abl)
    abl.setTitle(self.tr('Initialize from the atmospheric boundary layer profile'))
    section = CollapsibleGroup(self.tr('Atmospheric Boundary Layer'), 'gw6AblSection', self)
    section.setBodyWidget(abl)
    layout.insertWidget(layout.indexOf(self._ui.tabWidget) + 1, section)
    self._gw6AblSection = section
    if abl.isChecked():
        section.setCollapsed(False)


_InitializationPage_init_before_gw6 = InitializationPage.__init__


def _InitializationPage_init_gw6(self, parent):
    _InitializationPage_init_before_gw6(self, parent)
    _regroupInitializationPageGW6(self)


_InitializationPage_init_gw6.__wrapped__ = _InitializationPage_init_before_gw6
InitializationPage.__init__ = _InitializationPage_init_gw6

_InitializationPage_load_before_gw6 = InitializationPage._load


def _InitializationPage_load_gw6(self, *args, **kwargs):
    result = _InitializationPage_load_before_gw6(self, *args, **kwargs)
    section = getattr(self, '_gw6AblSection', None)
    if section is not None and self._ablGroup.isChecked():
        section.setCollapsed(False)
    return result


_InitializationPage_load_gw6.__wrapped__ = _InitializationPage_load_before_gw6
InitializationPage._load = _InitializationPage_load_gw6

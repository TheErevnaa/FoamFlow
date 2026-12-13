#!/usr/bin/env python
# -*- coding: utf-8 -*-

from PySide6.QtWidgets import (QDialog, QWidget, QVBoxLayout, QHBoxLayout, 
                               QListWidget, QStackedWidget, QFormLayout, 
                               QComboBox, QLineEdit, QGroupBox, 
                               QDialogButtonBox, QMessageBox)
from PySide6.QtGui import QDoubleValidator, QIntValidator

from foamflow.coredb import coredb
from foamflow.coredb.coredb_writer import CoreDBWriter
from foamflow.coredb.numerical_db import NumericalDB


# OpenFOAM Foundation v13 `foamToC -all`, table GAMGAgglomeration.  The
# registry snapshot is gated by test_the_only_type_name_you_can_misspell.py so
# this product list cannot drift silently from the compiled runtime table.
GAMG_AGGLOMERATORS = ("algebraicPair", "dummy", "faceAreaPair")


DEFAULT_LINEAR_SOLVER_CONFIGS = {
    "p": {
        "solver": "PCG",
        "preconditioner": {
            "preconditioner": "GAMG",
            "smoother": "DIC",
            "tolerance": "1e-5",
            "relTol": "0.1",
        },
        "tolerance": "1e-6",
        "relTol": "0.1",
        "minIter": "",
        "maxIter": "",
    },
    # Symmetric Laplacian solve, so the momentum group's DILU is rejected
    # outright ("Unknown symmetric matrix preconditioner DILU").
    "pcorr": {
        "solver": "PCG",
        "preconditioner": "DIC",
        "tolerance": "0.001",
        "relTol": "0",
    },
    "p_rgh": {
        "solver": "PCG",
        "preconditioner": {
            "preconditioner": "GAMG",
            "smoother": "DIC",
            "tolerance": "1e-5",
            "relTol": "0.1",
        },
        "tolerance": "1e-6",
        "relTol": "0.1",
        "minIter": "",
        "maxIter": "",
    },
    "momentum": {
        "solver": "PBiCGStab",
        "preconditioner": "DILU",
        "tolerance": "1e-5",
        "relTol": "0.1",
        "minIter": "",
        "maxIter": "",
    },
    "energy": {
        "solver": "PBiCGStab",
        "preconditioner": {
            "preconditioner": "GAMG",
            "smoother": "DILU",
            "tolerance": "1e-5",
            "relTol": "0.1",
        },
        "tolerance": "1e-5",
        "relTol": "0.1",
        "minIter": "",
        "maxIter": "",
    },
    "rho": {
        "solver": "PBiCGStab",
        "preconditioner": "DILU",
        "tolerance": "1e-5",
        "relTol": "0.1",
        "minIter": "",
        "maxIter": "",
    },
    "alpha": {
        "solver": "smoothSolver",
        "smoother": "symGaussSeidel",
        "tolerance": "1e-8",
        "relTol": "0",
        "minIter": "",
        "maxIter": "",
    },
    # Mirrors the alpha group; the tutorials that give the cloud its own entry
    # run it on GAMG rather than the generic smoothSolver.
    "cloudAlpha": {
        "solver": "GAMG",
        "smoother": "GaussSeidel",
        "tolerance": "1e-06",
        "relTol": "0.1",
    },
    "cellDisplacement": {
        "solver": "GAMG",
        "smoother": "GaussSeidel",
        "tolerance": "1e-5",
        "relTol": "0",
        "cacheAgglomeration": "true",
        "nCellsInCoarsestLevel": "10",
        "agglomerator": "faceAreaPair",
        "mergeLevels": "1",
    },
    "radiation": {
        "solver": "GAMG",
        "smoother": "GaussSeidel",
        "tolerance": "1e-6",
        "relTol": "0.01",
    },
    "shock": {
        "solver": "smoothSolver",
        "smoother": "GaussSeidel",
        "tolerance": "1e-06",
        "relTol": "0",
    },
    # Residence time. Defaults mirror the momentum group, which is what its
    # solve inherited before it had a group of its own.
    "age": {
        "solver": "PBiCGStab",
        "preconditioner": "DILU",
        "tolerance": "1e-7",
        "relTol": "0.1",
    },
    # potentialFoam's velocity potential; defaults mirror what the writer used
    # to emit as a literal.
    "Phi": {
        "solver": "GAMG",
        "smoother": "DIC",
        "tolerance": "1e-6",
        "relTol": "0.01",
    },
}
# LWB-020 / GG-358 / GG-441: turbulence fields; unset, they follow momentum.
DEFAULT_LINEAR_SOLVER_CONFIGS["turbulence"] = dict(DEFAULT_LINEAR_SOLVER_CONFIGS["momentum"])
# GG-334 / GG-428 / GG-431 / GG-455: user scalars and species mass fractions (T,
# Yi, O2, N2, ...); unset, they follow momentum, as they did before this group.
DEFAULT_LINEAR_SOLVER_CONFIGS["scalar"] = dict(DEFAULT_LINEAR_SOLVER_CONFIGS["momentum"])
# GG-698: the alpha diffusion solve ("alpha.*Diffusion"); t077_dahl states PCG/DIC
# 1e-6 relTol 0 (minIter 1 is authorable; the dialog default is blank).
DEFAULT_LINEAR_SOLVER_CONFIGS["alphaDiffusion"] = {
    "solver": "PCG",
    "preconditioner": "DIC",
    "tolerance": "1e-6",
    "relTol": "0",
    "minIter": "",
}
# GG-054 / GG-058: solidDisplacement D. The tutorials differ (beamEndLoad 1e-10 /
# relTol 0.99, plateHole 1e-6 / 0.9), so the dialog offers the v13 GAMG default
# (GaussSeidel smoother) and the user edits it.
DEFAULT_LINEAR_SOLVER_CONFIGS["D"] = {
    "solver": "GAMG",
    "smoother": "GaussSeidel",
    "tolerance": "1e-6",
    "relTol": "0.9",
}


class SolverConfigWidget(QWidget):
    def __init__(self, group_name, parent=None):
        super().__init__(parent)
        self.group_name = group_name
        self.setObjectName(f'linearSolver_{group_name}')
        self.xpath = f"{NumericalDB.NUMERICAL_CONDITIONS_XPATH}/linearSolvers/{group_name}"
        self._loading = False
        self._dirty = False
        
        self.layout = QVBoxLayout(self)
        self.layout.setContentsMargins(0, 0, 0, 0)
        
        self.form = QFormLayout()
        self.layout.addLayout(self.form)
        
        # Solver
        self.solverCombo = QComboBox()
        # The full lduMatrix solver set, not a subset of it. A sweep over every
        # fvSolution shipped with OpenFOAM 13 uses seven names; this list had
        # five, and the two it omitted are the ones roomResidenceTime (PBiCG)
        # and the coupled solid case (PBiCCCG) actually ask for — so those cases
        # could not state their own solver at all. Preconditioners and smoothers
        # were already complete by the same measure.
        self.solverCombo.addItems(_offered(group_name, ["PCG", "PBiCG", "PBiCGStab", "PBiCCCG", "PBiCICG",
                                   "GAMG", "smoothSolver", "diagonal"]))
        self.form.addRow(self.tr("Solver"), self.solverCombo)
        
        # Preconditioner
        self.precondCombo = QComboBox()
        self.precondCombo.addItems(_offered(group_name, ["none", "DIC", "DILU", "GAMG"]))
        self.form.addRow(self.tr("Preconditioner"), self.precondCombo)
        
        # Smoother
        self.smootherCombo = QComboBox()
        self.smootherCombo.addItems(_offered(group_name, ["GaussSeidel", "symGaussSeidel", "DIC", "DILU", "DICGaussSeidel"]))
        self.form.addRow(self.tr("Smoother"), self.smootherCombo)
        
        # Tolerance
        self.toleranceEdit = QLineEdit()
        self.form.addRow(self.tr("Tolerance"), self.toleranceEdit)
        
        # RelTol
        self.relTolEdit = QLineEdit()
        self.form.addRow(self.tr("Relative Tolerance"), self.relTolEdit)
        
        # MinIter
        self.minIterEdit = QLineEdit()
        self.form.addRow(self.tr("Min Iterations"), self.minIterEdit)
        
        # MaxIter
        self.maxIterEdit = QLineEdit()
        self.form.addRow(self.tr("Max Iterations"), self.maxIterEdit)
        
        # GAMG Preconditioner Group
        self.precondGroup = QGroupBox(self.tr("GAMG Preconditioner Settings"))
        self.precondForm = QFormLayout(self.precondGroup)
        self.precondSmootherCombo = QComboBox()
        self.precondSmootherCombo.addItems(_offered(group_name, ["DIC", "DILU", "GaussSeidel", "symGaussSeidel", "DICGaussSeidel"]))  # GG-233 / GG-406 / GG-409: the tutorials use DICGaussSeidel
        self.precondForm.addRow(self.tr("Smoother"), self.precondSmootherCombo)
        self.precondTolEdit = QLineEdit()
        self.precondForm.addRow(self.tr("Tolerance"), self.precondTolEdit)
        self.precondRelTolEdit = QLineEdit()
        self.precondForm.addRow(self.tr("Relative Tolerance"), self.precondRelTolEdit)
        self.precondCacheAggCombo = QComboBox()
        self.precondCacheAggCombo.addItems(["", "true", "false"])
        self.precondForm.addRow(self.tr("Cache Agglomeration"), self.precondCacheAggCombo)
        self.layout.addWidget(self.precondGroup)

        # R2-fix3 S: sweep counts. Blank = the v13 default, so nothing is written.
        self.sweepsGroup = QGroupBox(self.tr("Sweep Counts"))
        self.sweepsForm = QFormLayout(self.sweepsGroup)
        self.nSweepsEdit = QLineEdit()
        self.sweepsForm.addRow(self.tr("nSweeps (smoothSolver)"), self.nSweepsEdit)
        self.nPreSweepsEdit = QLineEdit()
        self.sweepsForm.addRow(self.tr("nPreSweeps (GAMG)"), self.nPreSweepsEdit)
        self.nPostSweepsEdit = QLineEdit()
        self.sweepsForm.addRow(self.tr("nPostSweeps (GAMG)"), self.nPostSweepsEdit)
        self.nVcyclesEdit = QLineEdit()
        self.sweepsForm.addRow(self.tr("nVcycles (GAMG)"), self.nVcyclesEdit)
        self.layout.addWidget(self.sweepsGroup)
        
        # GAMG Agglomeration Group
        self.gamgGroup = QGroupBox(self.tr("GAMG Agglomeration Settings"))
        self.gamgForm = QFormLayout(self.gamgGroup)
        self.cacheAgglomerationCombo = QComboBox()
        self.cacheAgglomerationCombo.addItems(["true", "false"])
        self.gamgForm.addRow(self.tr("Cache Agglomeration"), self.cacheAgglomerationCombo)
        self.nCellsCoarsestEdit = QLineEdit()
        self.gamgForm.addRow(self.tr("nCells in Coarsest Level"), self.nCellsCoarsestEdit)
        # A runtime-selected type, not free text.  All three names come from
        # the Foundation-v13 GAMGAgglomeration table; a typo is otherwise valid
        # against the string-valued XSD and fails only when OpenFOAM starts.
        self.agglomeratorEdit = QComboBox()
        self.agglomeratorEdit.addItems(GAMG_AGGLOMERATORS)
        self.gamgForm.addRow(self.tr("Agglomerator"), self.agglomeratorEdit)
        self.mergeLevelsEdit = QLineEdit()
        self.gamgForm.addRow(self.tr("Merge Levels"), self.mergeLevelsEdit)
        # GSOL SOL-012: GAMGSolver.C:313-315 switches; blank = v13 default.
        # FA-A79-17: the GAMG preconditioner reads them too (it is a GAMGSolver), so
        # they sit in their own group, shown for a GAMG solver or preconditioner.
        self.gamgSwitchGroup = QGroupBox(self.tr("GAMG Switches"))
        self.gamgSwitchForm = QFormLayout(self.gamgSwitchGroup)
        for _attr, _label in (('directSolveCoarsestCombo', "Direct Solve Coarsest"),
                              ('interpolateCorrectionCombo', "Interpolate Correction"),
                              ('scaleCorrectionCombo', "Scale Correction")):
            _combo = QComboBox()
            _combo.addItems(["", "yes", "no"])
            _combo.currentIndexChanged.connect(self._markDirty)
            setattr(self, _attr, _combo)
            self.gamgSwitchForm.addRow(self.tr(_label), _combo)
        self.layout.addWidget(self.gamgGroup)
        self.layout.addWidget(self.gamgSwitchGroup)

        # Final-Corrector Group.
        # OpenFOAM consults `<field>Final` on the last corrector of a time step.
        # The writer derives it from the settings above with relTol forced to 0,
        # which is the `pFinal { $p; relTol 0; }` form the tutorials normally
        # use. These fields exist for the cases where the final corrector is a
        # genuinely different solve: sloshingTank2D runs p_rgh on GAMG and
        # p_rghFinal on PCG with its own tolerance and iteration cap. Blank
        # means "inherit", so the group is inert until something is typed.
        self.finalGroup = QGroupBox(self.tr("Final Corrector Overrides"))
        self.finalGroup.setToolTip(self.tr(
            "Settings for the LAST corrector of a time step (<field>Final). "
            "Leave blank to inherit the values above with relTol 0."))
        self.finalForm = QFormLayout(self.finalGroup)
        self.finalSolverCombo = QComboBox()
        self.finalSolverCombo.addItems(
            _offered(group_name, ["", "PCG", "PBiCG", "PBiCGStab", "PBiCCCG", "PBiCICG", "GAMG", "smoothSolver",
             "diagonal"]))
        self.finalForm.addRow(self.tr("Solver"), self.finalSolverCombo)
        self.finalPrecondCombo = QComboBox()
        self.finalPrecondCombo.addItems(_offered(group_name, ["", "none", "DIC", "DILU", "GAMG"]))
        self.finalForm.addRow(self.tr("Preconditioner"), self.finalPrecondCombo)
        self.finalSmootherCombo = QComboBox()
        self.finalSmootherCombo.addItems(
            _offered(group_name, ["", "GaussSeidel", "symGaussSeidel", "DIC", "DILU", "DICGaussSeidel"]))
        self.finalForm.addRow(self.tr("Smoother"), self.finalSmootherCombo)
        self.finalToleranceEdit = QLineEdit()
        self.finalForm.addRow(self.tr("Tolerance"), self.finalToleranceEdit)
        self.finalRelTolEdit = QLineEdit()
        self.finalRelTolEdit.setToolTip(self.tr(
            "Blank leaves the final corrector at relTol 0, which is what makes "
            "the time step converge before time advances."))
        self.finalForm.addRow(self.tr("Relative Tolerance"), self.finalRelTolEdit)
        self.finalMaxIterEdit = QLineEdit()
        self.finalForm.addRow(self.tr("Max Iterations"), self.finalMaxIterEdit)
        # GG-985 / LWB-123 and GG-129/234/407/408/414: the final corrector's GAMG preconditioner.
        self.finalPrecondTolEdit = QLineEdit()
        self.finalForm.addRow(self.tr("Preconditioner Tolerance"), self.finalPrecondTolEdit)
        self.finalNPreSweepsEdit = QLineEdit()
        self.finalForm.addRow(self.tr("nPreSweeps"), self.finalNPreSweepsEdit)
        self.finalNVcyclesEdit = QLineEdit()
        self.finalForm.addRow(self.tr("nVcycles"), self.finalNVcyclesEdit)
        self.layout.addWidget(self.finalGroup)
        # FA-RG3-4: the age function object solves after the PIMPLE loop, so
        # ageFinal is never looked up (fvMatrixSolve.C:282-345).
        self.finalGroup.setVisible(group_name != "age")

        # Publish the complete group-scoped map before construction returns.
        # Keeping this declarative table lets both the runtime probe and the
        # source-side address deriver see the same factory contract.
        for attr, suffix in (
            ('solverCombo', 'solver'),
            ('precondCombo', 'preconditioner'),
            ('smootherCombo', 'smoother'),
            ('toleranceEdit', 'tolerance'),
            ('relTolEdit', 'relTol'),
            ('minIterEdit', 'minIter'),
            ('maxIterEdit', 'maxIter'),
            ('precondSmootherCombo', 'precondSmoother'),
            ('precondTolEdit', 'precondTolerance'),
            ('precondRelTolEdit', 'precondRelTol'),
            ('cacheAgglomerationCombo', 'cacheAgglomeration'),
            ('nCellsCoarsestEdit', 'nCellsInCoarsestLevel'),
            ('agglomeratorEdit', 'agglomerator'),
            ('mergeLevelsEdit', 'mergeLevels'),
            ('nSweepsEdit', 'nSweeps'),
            ('nPreSweepsEdit', 'nPreSweeps'),
            ('nPostSweepsEdit', 'nPostSweeps'),
            ('nVcyclesEdit', 'nVcycles'),
            ('precondCacheAggCombo', 'preconditionerCacheAgglomeration'),
            ('directSolveCoarsestCombo', 'directSolveCoarsest'),
            ('interpolateCorrectionCombo', 'interpolateCorrection'),
            ('scaleCorrectionCombo', 'scaleCorrection'),
            ('finalPrecondTolEdit', 'final_preconditionerTolerance'),
            ('finalNPreSweepsEdit', 'final_nPreSweeps'),
            ('finalNVcyclesEdit', 'final_nVcycles'),
            ('finalSolverCombo', 'final_solver'),
            ('finalPrecondCombo', 'final_preconditioner'),
            ('finalSmootherCombo', 'final_smoother'),
            ('finalToleranceEdit', 'final_tolerance'),
            ('finalRelTolEdit', 'final_relTol'),
            ('finalMaxIterEdit', 'final_maxIter'),
        ):
            getattr(self, attr).setObjectName(
                f'linearSolver_{group_name}_{suffix}')

        # Tooltips
        self.solverCombo.setToolTip(self.tr("Choose the linear solver algorithm (e.g., PCG for symmetric matrices, PBiCGStab for asymmetric, GAMG for geometric-algebraic multi-grid)."))
        self.precondCombo.setToolTip(self.tr("Preconditioner to improve solver convergence rate."))
        self.smootherCombo.setToolTip(self.tr("Smoother used in smoothSolver or multi-grid (GAMG) solver."))
        
        self.toleranceEdit.setToolTip(self.tr("Absolute solver tolerance (e.g., 1e-6)."))
        self.relTolEdit.setToolTip(self.tr("Relative solver tolerance (e.g., 0.1)."))
        self.minIterEdit.setToolTip(self.tr("Minimum number of solver iterations."))
        self.maxIterEdit.setToolTip(self.tr("Maximum number of solver iterations."))
        
        self.precondSmootherCombo.setToolTip(self.tr("Smoother for GAMG preconditioner."))
        self.precondTolEdit.setToolTip(self.tr("Tolerance for GAMG preconditioner."))
        self.precondRelTolEdit.setToolTip(self.tr("Relative tolerance for GAMG preconditioner."))
        self.cacheAgglomerationCombo.setToolTip(self.tr("Cache the multi-grid agglomeration pattern between steps."))
        self.nCellsCoarsestEdit.setToolTip(self.tr("Number of cells in the coarsest multi-grid level."))
        self.agglomeratorEdit.setToolTip(self.tr("Multi-grid cell agglomeration method (e.g., faceAreaPair)."))
        self.mergeLevelsEdit.setToolTip(self.tr("Number of levels to merge during multi-grid coarsen."))

        # Validators
        val_double = QDoubleValidator(self)
        val_double.setBottom(0.0)
        val_int = QIntValidator(self)
        val_int.setBottom(1)
        
        self.toleranceEdit.setValidator(val_double)
        self.relTolEdit.setValidator(val_double)
        self.precondTolEdit.setValidator(val_double)
        self.precondRelTolEdit.setValidator(val_double)
        
        self.minIterEdit.setValidator(QIntValidator(0, 2147483647, self))  # WB-239: v13 minIter default 0 (lduMatrixSolver.C:161)
        # maxIter accepts 0: OpenFOAM reads it as "do not solve this equation",
        # which is how an isothermal multiphase case switches its energy
        # equation off. The shared bottom-1 validator made that untypeable.
        val_max_iter = QIntValidator(self)
        val_max_iter.setBottom(0)
        self.maxIterEdit.setValidator(val_max_iter)
        self.nCellsCoarsestEdit.setValidator(val_int)
        self.mergeLevelsEdit.setValidator(val_int)

        # Connections
        self.solverCombo.currentIndexChanged.connect(self._onSolverChanged)
        self.precondCombo.currentIndexChanged.connect(self._onPrecondChanged)
        for combo in (
                self.solverCombo,
                self.precondCombo,
                self.smootherCombo,
                self.precondSmootherCombo,
                self.cacheAgglomerationCombo,
                self.agglomeratorEdit,
                self.finalSolverCombo,
                self.finalPrecondCombo,
                self.finalSmootherCombo):
            combo.currentIndexChanged.connect(self._markDirty)
        for edit in (
                self.toleranceEdit,
                self.relTolEdit,
                self.minIterEdit,
                self.maxIterEdit,
                self.precondTolEdit,
                self.precondRelTolEdit,
                self.nCellsCoarsestEdit,
                self.mergeLevelsEdit,
                self.finalToleranceEdit,
                self.finalRelTolEdit,
                self.finalMaxIterEdit):
            edit.textChanged.connect(self._markDirty)
        self.finalToleranceEdit.setValidator(val_double)
        self.finalRelTolEdit.setValidator(val_double)
        self.finalMaxIterEdit.setValidator(val_max_iter)
        self.finalPrecondTolEdit.setValidator(val_double)
        for _edit in (self.nSweepsEdit, self.nPreSweepsEdit, self.nPostSweepsEdit,
                      self.nVcyclesEdit, self.finalNPreSweepsEdit, self.finalNVcyclesEdit):
            _edit.setValidator(val_max_iter)
            _edit.textChanged.connect(self._markDirty)
        self.finalPrecondTolEdit.textChanged.connect(self._markDirty)
        self.precondCacheAggCombo.currentIndexChanged.connect(self._markDirty)
        self.solverCombo.currentIndexChanged.connect(self._updateSweepsVisibility)
        self.precondCombo.currentIndexChanged.connect(self._updateSweepsVisibility)
        self._updateSweepsVisibility()
        
        self._onSolverChanged()

    def _updateSweepsVisibility(self, *args):
        """Sweep counts follow the solver: nSweeps for smoothSolver, the GAMG
        cycle counts for a GAMG solver or a GAMG preconditioner."""
        solver = self.solverCombo.currentText()
        gamg = solver == "GAMG" or (solver in ("PCG", "PBiCG", "PBiCGStab")
                                    and self.precondCombo.currentText() == "GAMG")
        smooth = solver == "smoothSolver"
        self.sweepsGroup.setVisible(gamg or smooth)
        self.gamgSwitchGroup.setVisible(gamg)
        # FA-RG3-7: nVcycles is read by the GAMG preconditioner only (GAMGPreconditioner.C:77)
        for edit, shown in ((self.nSweepsEdit, smooth), (self.nPreSweepsEdit, gamg),
                            (self.nPostSweepsEdit, gamg),
                            (self.nVcyclesEdit, gamg and solver != "GAMG")):
            edit.setVisible(shown)
            self.sweepsForm.labelForField(edit).setVisible(shown)
        self.precondCacheAggCombo.setVisible(gamg and solver != "GAMG")
        self.precondForm.labelForField(self.precondCacheAggCombo).setVisible(gamg and solver != "GAMG")

    def _markDirty(self, *args):
        if not self._loading:
            self._dirty = True

    def isDirty(self):
        return self._dirty
        
    def _onSolverChanged(self):
        solver = self.solverCombo.currentText()
        if solver == "GAMG":
            self.precondCombo.hide()
            self.form.labelForField(self.precondCombo).hide()
            self.smootherCombo.show()
            self.form.labelForField(self.smootherCombo).show()
            self.toleranceEdit.show()
            self.form.labelForField(self.toleranceEdit).show()
            self.relTolEdit.show()
            self.form.labelForField(self.relTolEdit).show()
            self.minIterEdit.show()
            self.form.labelForField(self.minIterEdit).show()
            self.maxIterEdit.show()
            self.form.labelForField(self.maxIterEdit).show()
            
            self.precondGroup.hide()
            self.gamgGroup.show()
        elif solver in ("PCG", "PBiCG", "PBiCGStab", "PBiCCCG", "PBiCICG"):
            if solver in ("PBiCCCG", "PBiCICG") and self.precondCombo.currentText() not in ("DILU", "none", "diagonal"):
                # v13 coupled solvers take DILU, diagonal or none only
                self.precondCombo.setCurrentText("DILU")
            self.precondCombo.show()
            self.form.labelForField(self.precondCombo).show()
            self.smootherCombo.hide()
            self.form.labelForField(self.smootherCombo).hide()
            self.toleranceEdit.show()
            self.form.labelForField(self.toleranceEdit).show()
            self.relTolEdit.show()
            self.form.labelForField(self.relTolEdit).show()
            self.minIterEdit.show()
            self.form.labelForField(self.minIterEdit).show()
            self.maxIterEdit.show()
            self.form.labelForField(self.maxIterEdit).show()
            
            self.gamgGroup.hide()
            self._onPrecondChanged()
        elif solver == "smoothSolver":
            self.precondCombo.hide()
            self.form.labelForField(self.precondCombo).hide()
            self.smootherCombo.show()
            self.form.labelForField(self.smootherCombo).show()
            self.toleranceEdit.show()
            self.form.labelForField(self.toleranceEdit).show()
            self.relTolEdit.show()
            self.form.labelForField(self.relTolEdit).show()
            self.minIterEdit.show()
            self.form.labelForField(self.minIterEdit).show()
            self.maxIterEdit.show()
            self.form.labelForField(self.maxIterEdit).show()
            
            self.precondGroup.hide()
            self.gamgGroup.hide()
        elif solver == "diagonal":
            self.precondCombo.hide()
            self.form.labelForField(self.precondCombo).hide()
            self.smootherCombo.hide()
            self.form.labelForField(self.smootherCombo).hide()
            self.toleranceEdit.hide()
            self.form.labelForField(self.toleranceEdit).hide()
            self.relTolEdit.hide()
            self.form.labelForField(self.relTolEdit).hide()
            self.minIterEdit.hide()
            self.form.labelForField(self.minIterEdit).hide()
            self.maxIterEdit.hide()
            self.form.labelForField(self.maxIterEdit).hide()
            
            self.precondGroup.hide()
            self.gamgGroup.hide()
            
    def _onPrecondChanged(self):
        solver = self.solverCombo.currentText()
        if solver in ("PCG", "PBiCG", "PBiCGStab") and self.precondCombo.currentText() == "GAMG":
            self.precondGroup.show()
        else:
            self.precondGroup.hide()
            
    def load(self, db, defaults=None):
        self._loading = True
        self._apply_config(_group_default(self.group_name, defaults))

        try:
            solver = db.getValue(f"{self.xpath}/solver")
            if solver:
                self.solverCombo.setCurrentText(solver)
        except LookupError:
            pass
            
        try:
            precond = db.getValue(f"{self.xpath}/preconditioner")
            if precond:
                self.precondCombo.setCurrentText(precond)
        except LookupError:
            pass
            
        try:
            smoother = db.getValue(f"{self.xpath}/smoother")
            if smoother:
                self.smootherCombo.setCurrentText(smoother)
        except LookupError:
            pass
            
        for field, edit in [('tolerance', self.toleranceEdit),
                            ('relTol', self.relTolEdit),
                            ('minIter', self.minIterEdit),
                            ('maxIter', self.maxIterEdit),
                            ('preconditionerTolerance', self.precondTolEdit),
                            ('preconditionerRelTol', self.precondRelTolEdit),
                            ('nCellsInCoarsestLevel', self.nCellsCoarsestEdit),
                            ('mergeLevels', self.mergeLevelsEdit),
                            ('nSweeps', self.nSweepsEdit),
                            ('nPreSweeps', self.nPreSweepsEdit),
                            ('nPostSweeps', self.nPostSweepsEdit),
                            ('nVcycles', self.nVcyclesEdit)]:
            try:
                val = db.getValue(f"{self.xpath}/{field}")
                if val:
                    edit.setText(val)
            except LookupError:
                pass

        try:
            agglomerator = db.getValue(f"{self.xpath}/agglomerator")
            if agglomerator:
                self.agglomeratorEdit.setCurrentText(agglomerator)
        except LookupError:
            pass
                
        # Final-corrector overrides. Absent for almost every case; blank means
        # "inherit the base entry with relTol 0".
        for field, widget in [('solver', self.finalSolverCombo),
                              ('preconditioner', self.finalPrecondCombo),
                              ('smoother', self.finalSmootherCombo),
                              ('tolerance', self.finalToleranceEdit),
                              ('relTol', self.finalRelTolEdit),
                              ('maxIter', self.finalMaxIterEdit),
                              ('preconditionerTolerance', self.finalPrecondTolEdit),
                              ('nPreSweeps', self.finalNPreSweepsEdit),
                              ('nVcycles', self.finalNVcyclesEdit)]:
            try:
                val = db.getValue(f"{self.xpath}/final/{field}")
            except LookupError:
                continue
            if not val:
                continue
            if isinstance(widget, QComboBox):
                widget.setCurrentText(val)
            else:
                widget.setText(val)

        try:
            precondSmoother = db.getValue(f"{self.xpath}/preconditionerSmoother")
            if precondSmoother:
                self.precondSmootherCombo.setCurrentText(precondSmoother)
        except LookupError:
            pass
            
        for _attr, _leaf in (('directSolveCoarsestCombo', 'directSolveCoarsest'),
                             ('interpolateCorrectionCombo', 'interpolateCorrection'),
                             ('scaleCorrectionCombo', 'scaleCorrection')):
            try:
                getattr(self, _attr).setCurrentText(
                    db.getValue(f"{self.xpath}/{_leaf}") or "")
            except LookupError:
                getattr(self, _attr).setCurrentText("")

        try:
            pcAgg = db.getValue(f"{self.xpath}/preconditionerCacheAgglomeration")
            if pcAgg:
                self.precondCacheAggCombo.setCurrentText(pcAgg)
        except LookupError:
            pass

        try:
            cacheAgg = db.getValue(f"{self.xpath}/cacheAgglomeration")
            if cacheAgg:
                self.cacheAgglomerationCombo.setCurrentText(cacheAgg)
        except LookupError:
            pass
            
        self._onSolverChanged()
        self._updateSweepsVisibility()
        self._loading = False
        self._dirty = False

    def _apply_config(self, config):
        self.solverCombo.setCurrentText(str(config.get("solver", "PCG")))

        precond = config.get("preconditioner", "none")
        if isinstance(precond, dict):
            self.precondCombo.setCurrentText(str(precond.get("preconditioner", "GAMG")))
            self.precondSmootherCombo.setCurrentText(str(precond.get("smoother", "DIC")))
            self.precondTolEdit.setText(str(precond.get("tolerance", "")))
            self.precondRelTolEdit.setText(str(precond.get("relTol", "")))
        else:
            self.precondCombo.setCurrentText(str(precond or "none"))
            self.precondTolEdit.clear()
            self.precondRelTolEdit.clear()

        self.smootherCombo.setCurrentText(str(config.get("smoother", "GaussSeidel")))
        self.toleranceEdit.setText(str(config.get("tolerance", "")))
        self.relTolEdit.setText(str(config.get("relTol", "")))
        self.minIterEdit.setText(str(config.get("minIter", "")))
        self.maxIterEdit.setText(str(config.get("maxIter", "")))
        self.cacheAgglomerationCombo.setCurrentText(str(config.get("cacheAgglomeration", "true")))
        self.nCellsCoarsestEdit.setText(str(config.get("nCellsInCoarsestLevel", "")))
        self.agglomeratorEdit.setCurrentText(
            str(config.get("agglomerator", "faceAreaPair")))
        self.mergeLevelsEdit.setText(str(config.get("mergeLevels", "")))

    # What OK stores for a group (linear_solver_rules.group_xml, from the
    # values below), in the linearSolverConfigType sequence order:
    #   solver                      always (diagonal: nothing else but <final>)
    #   preconditioner              the segregated Krylov solvers (PCG, PBiCG,
    #                               PBiCGStab, PBiCCCG, PBiCICG)
    #   tolerance, relTol           when filled
    #   minIter, maxIter            Krylov, smoothSolver and GAMG, when filled
    #   smoother                    smoothSolver and GAMG
    #   preconditionerSmoother,     PCG / PBiCG / PBiCGStab with the GAMG
    #   preconditionerTolerance,    preconditioner (the two numbers when filled)
    #   preconditionerRelTol
    #   cacheAgglomeration          GAMG; nCellsInCoarsestLevel, agglomerator,
    #                               mergeLevels when filled
    #   nSweeps                     smoothSolver, when filled
    #   nPreSweeps, nPostSweeps,    GAMG solver or GAMG preconditioner, when
    #   directSolveCoarsest,        filled; nVcycles and
    #   interpolateCorrection,      preconditionerCacheAgglomeration only for
    #   scaleCorrection             the GAMG preconditioner
    #   processorAgglomerator       GAMG solver or preconditioner, when chosen;
    #                               nAgglomeratingCells for procFaces, the table
    #                               for manual (OK refuses a procFaces without
    #                               cells and an empty or broken table)
    #   final/...                   the filled final-corrector rows (not age)
    # The coupled smooth solver (momentum) is stored as v13 reads it: solver
    # SmoothSolver, tolerance, relTol, minIter, maxIter, smoother GaussSeidel,
    # nSweeps.
    #: control key (the object name is linearSolver_<group>_<key>) -> the
    #: attribute holding it; the manual table is "processorAgglomeration".
    _VALUE_ATTRS = {
        'solver': 'solverCombo',
        'preconditioner': 'precondCombo',
        'smoother': 'smootherCombo',
        'tolerance': 'toleranceEdit',
        'relTol': 'relTolEdit',
        'minIter': 'minIterEdit',
        'maxIter': 'maxIterEdit',
        'precondSmoother': 'precondSmootherCombo',
        'precondTolerance': 'precondTolEdit',
        'precondRelTol': 'precondRelTolEdit',
        'cacheAgglomeration': 'cacheAgglomerationCombo',
        'nCellsInCoarsestLevel': 'nCellsCoarsestEdit',
        'agglomerator': 'agglomeratorEdit',
        'mergeLevels': 'mergeLevelsEdit',
        'nSweeps': 'nSweepsEdit',
        'nPreSweeps': 'nPreSweepsEdit',
        'nPostSweeps': 'nPostSweepsEdit',
        'nVcycles': 'nVcyclesEdit',
        'preconditionerCacheAgglomeration': 'precondCacheAggCombo',
        'directSolveCoarsest': 'directSolveCoarsestCombo',
        'interpolateCorrection': 'interpolateCorrectionCombo',
        'scaleCorrection': 'scaleCorrectionCombo',
        'final_solver': 'finalSolverCombo',
        'final_preconditioner': 'finalPrecondCombo',
        'final_smoother': 'finalSmootherCombo',
        'final_tolerance': 'finalToleranceEdit',
        'final_relTol': 'finalRelTolEdit',
        'final_maxIter': 'finalMaxIterEdit',
        'final_preconditionerTolerance': 'finalPrecondTolEdit',
        'final_nPreSweeps': 'finalNPreSweepsEdit',
        'final_nVcycles': 'finalNVcyclesEdit',
        'processorAgglomerator': 'processorAgglomeratorCombo',
        'nAgglomeratingCells': 'nAgglomeratingCellsEdit',
    }

    def values(self):
        """The group's controls as the rules take them: key -> the shown text
        (combo or box), and the manual processor agglomeration table as
        [merge level, processor groups] rows. OK hands these to
        linear_solver_rules (refusal, steps); numerics.linear_solvers.set
        takes the same keys."""
        out = {}
        for key, attr in self._VALUE_ATTRS.items():
            widget = getattr(self, attr)
            out[key] = widget.currentText() if isinstance(widget, QComboBox) else widget.text()
        table = self.processorAgglomerationTable
        out["processorAgglomeration"] = [
            [(table.item(r, c).text().strip() if table.item(r, c) else "") for c in (0, 1)]
            for r in range(table.rowCount())]
        return out


class LinearSolversDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("linearSolversDialog")
        self.setWindowTitle(self.tr("Linear Solvers Settings"))
        self.resize(600, 500)
        
        self.main_layout = QVBoxLayout(self)
        
        self.body_layout = QHBoxLayout()
        self.main_layout.addLayout(self.body_layout)
        
        # Left Group Selector
        self.groupList = QListWidget()
        self.groupList.setObjectName('groupList')
        self.groupList.setFixedWidth(180)
        self.body_layout.addWidget(self.groupList)
        
        # Right Stacked Config
        self.configStack = QStackedWidget()
        self.body_layout.addWidget(self.configStack)
        
        # Add solver groups
        self.groups = [
            ("p", self.tr("Pressure (p)")),
            # pcorr is a separate solve to p — it corrects the flux after mesh
            # motion or a topology change, on a symmetric matrix. Listed next to
            # p because that is what it corrects.
            ("pcorr", self.tr("Flux Correction (pcorr)")),
            ("p_rgh", self.tr("Pressure (p_rgh)")),
            ("momentum", self.tr("Momentum (U, k, omega, etc.)")),
            ("turbulence", self.tr("Turbulence (k, epsilon, omega, nuTilda)")),
            ("energy", self.tr("Energy (h, e)")),
            ("rho", self.tr("Density (rho)")),
            ("alpha", self.tr("Multiphase (alpha)")),
            # The Lagrangian cloud's own volume-fraction solve.
            ("cloudAlpha", self.tr("Cloud Volume Fraction (cloud:alpha)")),
            ("cellDisplacement", self.tr("Cell Displacement")),
            ("radiation", self.tr("Radiation")),
            ("shock", self.tr("Shock Solver")),
            ("age", self.tr("Residence Time (age)")),
            ("Phi", self.tr("Velocity Potential (Phi)")),
            # GG-334 / GG-428 / GG-431 / GG-455: scalar and species transport.
            ("scalar", self.tr("Scalars and Species (T, Yi)")),
            # GG-698: the alpha diffusion solve (inert unless alpha diffusion is on).
            ("alphaDiffusion", self.tr("Alpha Diffusion")),
            # GG-054 / GG-058: the solidDisplacement displacement solve.
            ("D", self.tr("Displacement (solidDisplacement D)")),
        ]
        
        self.widgets = {}
        for db_name, display_name in self.groups:
            self.groupList.addItem(display_name)
            widget = SolverConfigWidget(db_name, self)
            self.widgets[db_name] = widget
            self.configStack.addWidget(widget)
            
        self.groupList.currentRowChanged.connect(self.configStack.setCurrentIndex)
        self.groupList.setCurrentRow(0)
        
        # Button box
        self.buttonBox = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel)
        self.buttonBox.accepted.connect(self.accept_changes)
        self.buttonBox.rejected.connect(self.reject)
        self.main_layout.addWidget(self.buttonBox)
        
        self.load()
        
    def load(self):
        db, defaults = coredb.CoreDB(), writer_linear_solver_defaults()
        for widget in self.widgets.values():
            widget.load(db, defaults); _restrict_alpha_offer(widget, db, _page_alpha_state(self.parent())); _follow_page_alpha_state(self)
            
    def accept_changes(self):
        from PySide6.QtCore import QCoreApplication
        from foamflow.commands.errors import CommandError, ValidationFailed
        from foamflow.commands.numerics import linear_solver_rules as rules, window_vf1 as route
        changed, regions = {name: w.values() for name, w in self.widgets.items() if w.isDirty()}, self.regionChanges()
        refused = rules.refusal(changed)    # procFaces without cells, then a manual table
        if refused:
            context = 'LinearSolversDialog' if refused[1] == rules.PROCFACES_NEEDS_CELLS else 'SolverConfigWidget'
            QMessageBox.critical(self, self.tr("Input Error"), QCoreApplication.translate(context, refused[1]))
            return
        if not (changed or regions) or not route.routed():
            return self.accept() if not (changed or regions) else None
        # VF1: OK runs numerics.linear_solvers.set (a named group is written whole); a key OK does not store is sent only empty
        groups = {g: {k: x for k, x in v.items() if k in rules.written(g, v) or x in ('', [])} for g, v in changed.items()}
        try:
            route.call('numerics.linear_solvers.set', {'groups': groups, **({'regions': regions} if regions else {})})
        except CommandError as e:   # the operation's text is the batch writer's (linear_solver_ops._writer_message)
            QMessageBox.critical(self, self.tr("Input Error"), e.errors[0]['message'] if isinstance(e, ValidationFailed) and e.errors else e.message)
            return
        self.accept()


def writer_linear_solver_defaults():
    """{group: config} as the fvSolution writer emits it for this case.

    FF-0010. The groups are case-wide but the writer's defaults depend on the
    region's physics (the pressure solver alone has three branches), so the
    first fluid region answers, which is the region the pressure, momentum and
    energy groups are chosen for. Empty when no case can be built yet; the
    static map then stands in.
    """
    try:
        from foamflow.coredb.region_db import RegionDB
        from foamflow.openfoam.system.fv_solution import (
            LinearSolverDefaultsProbe)
        from foamflow.openfoam.system.region_linear_solvers import asked_regions; rnames = asked_regions(coredb.CoreDB())
        if not rnames:
            return {}
        rname = rnames[0]
        for candidate in rnames:
            if RegionDB.getRegionProperties(candidate).isFluid():
                rname = candidate
                break
        return LinearSolverDefaultsProbe(rname).groupDefaults()
    except Exception:
        import logging
        logging.getLogger(__name__).debug(
            'writer linear-solver defaults unavailable; showing the static map',
            exc_info=True)
        return {}


def _group_default(group_name, defaults):
    """The writer's default for this group, else the static map's.

    The static map covers a group the current physics never emits (radiation
    with radiation off) and a case that cannot be built. An empty `maxIter` in
    it means "no cap", which is what the writer emits.
    """
    if defaults and group_name in defaults:
        return defaults[group_name]
    return DEFAULT_LINEAR_SOLVER_CONFIGS.get(group_name, {})

# OpenFOAM Foundation v13 lduMatrix tables: these preconditioner/smoother names
# are registered for symmetric matrices only (DIC, FDIC; DICGaussSeidel).
from foamflow.commands.numerics.linear_solver_rules import SYMMETRIC_ONLY_TYPE_NAMES  # noqa: E402 T9-W1: v13 table
# Groups whose every equation is convective, hence an asymmetric matrix: the
# momentum group solves U, k, epsilon, omega, Yi, ...
ASYMMETRIC_GROUPS = frozenset({"momentum", "turbulence", "scalar"})


def _offered(group_name, names):
    """The type names a group's combo may offer.

    An asymmetric-matrix group must not offer a symmetric-only name: v13 fails
    at the first solve with "Unknown asymmetric matrix preconditioner DIC.
    Valid: DILU GAMG diagonal none" (Phase-7 runtime row 97b58b0d13908862,
    LinearSolversDialog momentum preconditioner = DIC). The GAMG
    preconditioner's smoother combo defaulted to DIC, the same fault one level
    down. Defined at the end of the module so no cited line above moves.
    """
    if group_name in ASYMMETRIC_GROUPS:
        return [n for n in names if n not in SYMMETRIC_ONLY_TYPE_NAMES]
    return list(names)


ALPHA_GROUP = "alpha"
# v13 lduMatrix run-time tables: names registered for one matrix kind only,
# mapped to a counterpart registered for the other kind.
from foamflow.commands.numerics.linear_solver_rules import ALPHA_SYMMETRIC_ONLY  # noqa: E402 T9-W1: v13 table
# T9-W1: the operation's tables (read from the v13 support table); ALPHA_ASYMMETRIC_ONLY is rebound at the end
ALPHA_ASYMMETRIC_ONLY = {"DILU": "DIC", "DILUGaussSeidel": "DICGaussSeidel",
                         "PBiCG": "PBiCGStab"}
_ALPHA_COMBOS = ("solverCombo", "precondCombo", "smootherCombo",
                 "precondSmootherCombo", "finalSolverCombo",
                 "finalPrecondCombo", "finalSmootherCombo")
_MULES_XPATH = NumericalDB.NUMERICAL_CONDITIONS_XPATH + "/multiphase/useSemiImplicitMules"
_IPP_XPATH = NumericalDB.NUMERICAL_CONDITIONS_XPATH + "/multiphase/implicitPhasePressure"


def _db_true(db, xpath):
    try:
        return str(db.getValue(_mrmp_numerics(xpath, db))).strip().lower() in ("true", "yes", "on")  # MRMP lane Z
    except Exception:
        return False


def _is_multiphase_euler():
    try:
        from foamflow.openfoam.v13.euler_bc_policy import is_multiphase_euler; from foamflow.commands.numerics.conditions_rules import mp_region
        return bool(is_multiphase_euler(rname=mp_region()))
    except Exception:
        return False


def _restrict_alpha_offer(widget, db, state=None):
    """Show the alpha group's one-matrix-kind names disabled, with the reason.

    With semi-implicit MULES (MULESCorr) the v13 phase-fraction predictor is
    an asymmetric matrix, so DIC/FDIC/DICGaussSeidel and PCG cannot solve it
    (the writer substitutes DILU/DILUGaussSeidel/PBiCGStab and reports it).
    Without MULESCorr but with multiphaseEuler's implicitPhasePressure, the
    alpha system is a symmetric ddt + laplacian, so DILU/DILUGaussSeidel and
    PBiCG cannot solve it. A stored entry that is no longer offered is moved
    to its counterpart, which marks the group changed, so OK saves what will
    be written. Defined at the end of the module so no cited line above moves.
    """
    if getattr(widget, "group_name", None) == CLOUD_ALPHA_GROUP:
        _restrict_cloud_alpha_offer(widget, db)
        return
    if getattr(widget, "group_name", None) != ALPHA_GROUP:
        return
    # b109: `state` is the (MULES, implicitPhasePressure) pair the page SHOWS,
    # saved or not; None reads the saved values.
    mules, ipp = state if state is not None else (
        _db_true(db, _MULES_XPATH), _db_true(db, _IPP_XPATH))
    # b116: a stationary phase makes the writer strip MULESCorr, so no
    # asymmetric predictor is solved whatever the page's MULES choice.
    if mules and _stationary_phase_drops_mules(db):
        mules = False
    if mules:
        table = ALPHA_SYMMETRIC_ONLY
        reason = widget.tr(
            "Not available for the phase fraction while Semi-Implicit MULES is on: "
            "its predictor is an asymmetric matrix and {name} is registered for "
            "symmetric matrices only in OpenFOAM v13. Use {other}.")
    elif ipp and _is_multiphase_euler():
        table = ALPHA_ASYMMETRIC_ONLY
        reason = widget.tr(
            "Not available for the phase fraction while Implicit Phase Pressure is on: "
            "its pressure system is a symmetric matrix and {name} is registered for "
            "asymmetric matrices only in OpenFOAM v13. Use {other}.")
    else:
        table, reason = {}, ""
    _apply_alpha_offer(widget, db, table, reason)


def _apply_alpha_offer(widget, db, table, reason):
    """Disable each name in `table` in the group's combos, with `reason`, and
    move a current one to its counterpart."""
    # Moving a value is not an edit by itself: a project that stores no alpha
    # group (the writer's defaults are shown) must still store nothing when
    # the dialog is opened and accepted. Only a STORED disabled value makes
    # the group dirty, so OK persists what will be written.
    was_loading = getattr(widget, "_loading", False)
    widget._loading = True
    moved = False
    for attr in _ALPHA_COMBOS:
        combo = getattr(widget, attr, None)
        if combo is None:
            continue
        model = combo.model()
        for i in range(combo.count()):
            item = model.item(i) if hasattr(model, "item") else None
            if item is None:
                continue
            name = combo.itemText(i)
            off = name in table
            item.setEnabled(not off)
            item.setToolTip(reason.format(name=name, other=table[name]) if off else "")
        current = combo.currentText()
        if current in table:
            combo.setCurrentText(table[current])
            combo.setToolTip(reason.format(name=current, other=table[current]))
            moved = True
    widget._loading = was_loading
    if moved:
        try:
            stored = db.exists(widget.xpath)
        except Exception:
            stored = False
        if stored:
            widget._dirty = True


def _page_alpha_state(page):
    """(MULES, implicitPhasePressure) as the Numerical Conditions page shows
    them, saved or not, or None when the parent is not that page. b109: the
    dialog is modeless and opened from the page, so reading only the saved
    values offered the alpha names for the state BEFORE the page's edits."""
    try:
        ui = getattr(page, "_ui", None)
        radio = getattr(ui, "mulesSemiImplicit", None)
        control = getattr(page, "_phasePressure", None)
        box = getattr(control, "checkBox", None)
        if radio is None or box is None:
            return None
        return bool(radio.isChecked()), bool(box.isChecked())
    except Exception:
        return None


def _follow_page_alpha_state(dialog):
    """Re-apply the alpha offer whenever the page's MULES radios or its
    implicitPhasePressure checkbox change while the dialog is open."""
    page = dialog.parent()
    if getattr(dialog, "_followPageAlphaState", None) is not None:
        return  # load() runs again on a reload; connect once
    if _page_alpha_state(page) is None:
        return
    widget = getattr(dialog, "widgets", {}).get(ALPHA_GROUP)
    if widget is None:
        return

    def _reapply(*_args):
        try:
            state = _page_alpha_state(page)
            if state is not None:
                _restrict_alpha_offer(widget, coredb.CoreDB(), state)
        except RuntimeError:
            pass  # the dialog or the page was deleted

    dialog._followPageAlphaState = _reapply
    signals = [page._ui.mulesSemiImplicit.toggled,
               page._phasePressure.checkBox.toggled]
    explicit = getattr(page._ui, "mullesExplicit", None)
    if explicit is not None:
        signals.append(explicit.toggled)
    for signal in signals:
        signal.connect(_reapply)

    def _disconnect(*_args):
        for signal in signals:
            try:
                signal.disconnect(_reapply)
            except (RuntimeError, TypeError):
                pass

    dialog.destroyed.connect(_disconnect)
    dialog.finished.connect(_disconnect)


CLOUD_ALPHA_GROUP = "cloudAlpha"


def _stationary_phase_drops_mules(db):
    """b116: True when the writer strips MULESCorr from "alpha.*" because a
    phase is stationary (the same probe the writer uses)."""
    try:
        from foamflow.openfoam.system.fv_solution import (
            stationary_phase_drops_mules)
        from foamflow.openfoam.system.region_linear_solvers import asked_regions; return any(stationary_phase_drops_mules(r) for r in asked_regions(db))
    except Exception:
        return False


def _restrict_cloud_alpha_offer(widget, db):
    """b116: the cloud's volume-fraction group offers only the names valid for
    the one matrix MPPIC Implicit packing solves: d2dt2 + laplacian is
    symmetric, and applyGravity adds div(phiGByA, alpha), which makes it
    asymmetric (Implicit.C). Explicit or no packing solves no cloud:alpha
    matrix, so nothing is restricted. The writer judges the kind the same way
    (_cloud_alpha_matrix_kind) and swaps and reports any name it cannot use."""
    try:
        from foamflow.openfoam.system.fv_solution import (
            _cloud_alpha_matrix_kind)
        kind = _cloud_alpha_matrix_kind()
    except Exception:
        kind = None
    if kind == "asym":
        table = ALPHA_SYMMETRIC_ONLY
        reason = widget.tr(
            "Not available for the cloud volume fraction while implicit packing "
            "applies gravity: its packing system is an asymmetric matrix and {name} "
            "is registered for symmetric matrices only in OpenFOAM v13. Use {other}.")
    elif kind == "sym":
        table = ALPHA_ASYMMETRIC_ONLY
        reason = widget.tr(
            "Not available for the cloud volume fraction with implicit packing and "
            "no gravity: its packing system is a symmetric matrix and {name} is "
            "registered for asymmetric matrices only in OpenFOAM v13. Use {other}.")
    else:
        table, reason = {}, ""
    _apply_alpha_offer(widget, db, table, reason)


# Phase-7 runtime ledger, LinearSolversDialog RUN_FAIL rows (2026-10-13): the
# dialog offered names OpenFOAM v13 refuses for the matrix a group solves.
# v13 lduMatrix tables (src/OpenFOAM/matrices/lduMatrix, re-read 2026-10-14):
#   solvers     symmetric GAMG PBiCGStab PCG smoothSolver
#               asymmetric GAMG PBiCG PBiCGStab smoothSolver
#   smoothers   symmetric DIC DICGaussSeidel FDIC GaussSeidel
#               nonBlockingGaussSeidel symGaussSeidel
#               asymmetric DILU DILUGaussSeidel GaussSeidel
#               nonBlockingGaussSeidel symGaussSeidel
# so `none` is no smoother at all. `diagonal` is not in either solver table:
# lduMatrix::solver::New selects diagonalSolver itself for a diagonal matrix
# (any name passes) and refuses the name for every other matrix, so it is
# offered only where the v13 tutorials use it, on density. PBiCCCG is a coupled
# LduMatrix solver (cavityCoupledU, `type coupled`), which no writer path emits.
DIAGONAL_GROUPS = frozenset({"rho", "shock"})
# GG-241: the writer now emits the coupled form (`type coupled;` with vector
# tolerances, fv_solution._with_coupled_momentum), so the momentum group alone
# offers PBiCCCG / PBiCICG.
NEVER_SEGREGATED = ("PBiCCCG", "PBiCICG")
COUPLED_SOLVERS = ("PBiCCCG", "PBiCICG")
COUPLED_GROUPS = frozenset({"momentum"})
from foamflow.commands.numerics.linear_solver_rules import ASYMMETRIC_ONLY_TYPE_NAMES  # noqa: E402 T9-W1: v13 table
# pcorr is a Laplacian on every carrier (the writer pins it symmetric).
SYMMETRIC_GROUPS = frozenset({"pcorr"})

_offered_before_matrix_tables = _offered


def _offered(group_name, names):  # noqa: F811
    """`_offered`, also dropping what v13 refuses for every matrix of the
    group: `none` as a smoother is passed in no list any more, PBiCCCG
    everywhere, `diagonal` outside DIAGONAL_GROUPS, PCG on an asymmetric
    group and the asymmetric-only names on a symmetric one."""
    out = [n for n in _offered_before_matrix_tables(group_name, names)
           if (n not in NEVER_SEGREGATED or group_name in COUPLED_GROUPS)
           and (n != "diagonal" or group_name in DIAGONAL_GROUPS)]
    if group_name in ASYMMETRIC_GROUPS:
        out = [n for n in out if n != "PCG"]
    if group_name in SYMMETRIC_GROUPS:
        out = [n for n in out if n not in ASYMMETRIC_ONLY_TYPE_NAMES]
    return out


# Groups whose matrix kind depends on the case: the writer judges it
# (fv_solution.linear_solver_matrix_kinds) and the dialog follows.
_KIND_TABLES = {"asymmetric": ALPHA_SYMMETRIC_ONLY, "symmetric": ALPHA_ASYMMETRIC_ONLY}
_restrict_alpha_offer_before_matrix_kinds = _restrict_alpha_offer


def _restrict_alpha_offer(widget, db, state=None):  # noqa: F811
    """`_restrict_alpha_offer`, after disabling the other kind's names on a
    group whose matrix kind the case decides (p, p_rgh, energy)."""
    _restrict_matrix_kind_offer(widget, db)
    _restrict_alpha_offer_before_matrix_kinds(widget, db, state)


def _restrict_matrix_kind_offer(widget, db):
    group = getattr(widget, "group_name", None)
    try:
        from foamflow.openfoam.system.fv_solution import (
            linear_solver_matrix_kinds)
        kind = linear_solver_matrix_kinds().get(group)
    except Exception:
        kind = None
    table = _KIND_TABLES.get(kind)
    if not table:
        return
    reason = widget.tr(
        "Not available for this equation in this case: it is solved as a {kind} "
        "matrix and {name} is registered for the other kind only in OpenFOAM v13. "
        "Use {other}.").replace("{kind}", kind)
    _apply_alpha_offer(widget, db, table, reason)


# FF-0158 addendum (2026-10-14). The alpha group's default is a smoothSolver
# with no preconditioner, so choosing PBiCG/PBiCGStab showed and saved `none`,
# and v13 diverged in the first step on test_152 (SIGFPE, alpha.water
# ~ -1e14); with DILU it runs. No v13 tutorial solves alpha with `none`
# (PBiCGStab/DILU 9, PCG/DIC 3, PBiCGStab/DIC 3), so the alpha Krylov
# default is the writer's krylov_default_preconditioner (DILU; the alpha
# offer moves it to DIC where the phase-pressure system is symmetric).
# `none` stays offered: v13 registers it for both matrix kinds.
KRYLOV_DEFAULT_GROUPS = frozenset({ALPHA_GROUP})
_apply_config_before_krylov_default = SolverConfigWidget._apply_config


def _apply_config_krylov_default(self, config):
    _apply_config_before_krylov_default(self, config)
    if self.group_name in KRYLOV_DEFAULT_GROUPS and not config.get("preconditioner"):
        _set_krylov_default(self, "PBiCGStab")


def _set_krylov_default(widget, solver):
    from foamflow.openfoam.system.fv_solution import krylov_default_preconditioner
    precond = krylov_default_preconditioner(widget.group_name, solver)
    if isinstance(precond, dict):
        widget.precondCombo.setCurrentText(precond["preconditioner"])
        widget.precondSmootherCombo.setCurrentText(precond["smoother"])
    else:
        widget.precondCombo.setCurrentText(precond)


SolverConfigWidget._apply_config = _apply_config_krylov_default

# Names a project saved before 3d2950ab can hold that the combos no longer
# offer. setCurrentText ignored them, so the dialog showed the default while
# the writer emitted the stored name; they are now shown as what the writer
# emits (fv_solution._read_solver_config_legacy_safe) and the group is marked
# changed, so OK stores it.
_LEGACY_COMBO_FIELDS = (("solverCombo", "solver"), ("smootherCombo", "smoother"),
                        ("precondSmootherCombo", "preconditionerSmoother"),
                        ("finalSolverCombo", "final/solver"),
                        ("finalSmootherCombo", "final/smoother"))
_load_before_legacy_names = SolverConfigWidget.load


def _legacy_replacement(widget, field, stored, defaults):
    from foamflow.openfoam.system.fv_solution import (
        _LEGACY_SMOOTHER_NAMES, _LEGACY_SOLVER_NAMES)
    if field.endswith("solver"):
        if stored == "diagonal":
            if field == "final/solver":
                return ""
            return str(_group_default(widget.group_name, defaults).get("solver", "PBiCGStab"))
        return _LEGACY_SOLVER_NAMES.get(stored)
    return _LEGACY_SMOOTHER_NAMES.get(stored)


def _load_remapping_legacy_names(self, db, defaults=None):
    _load_before_legacy_names(self, db, defaults)
    self._loading = True
    moved = False
    for attr, field in _LEGACY_COMBO_FIELDS:
        combo = getattr(self, attr)
        try:
            stored = db.getValue(f"{self.xpath}/{field}")
        except LookupError:
            continue
        if not stored or combo.findText(stored) >= 0:
            continue
        new = _legacy_replacement(self, field, stored, defaults)
        if new is None or combo.findText(new) < 0:
            continue
        combo.setCurrentText(new)
        moved = True
        if attr == "solverCombo" and new in ("PCG", "PBiCG", "PBiCGStab"):
            try:
                has_precond = bool(db.getValue(f"{self.xpath}/preconditioner"))
            except LookupError:
                has_precond = False
            if not has_precond:
                _set_krylov_default(self, new)
    if moved:
        self._onSolverChanged()
        self._dirty = True
    self._loading = False


SolverConfigWidget.load = _load_remapping_legacy_names


# FF-0158 addendum 2 (2026-10-15). The groups whose default solve has no
# preconditioner (cloudAlpha, cellDisplacement, radiation, shock, Phi) showed
# `none` when PCG, PBiCG or PBiCGStab was chosen, and OK saved it. No v13
# tutorial solves those fields with `none` (cellMotionUx PCG/DIC 3, G PCG/DIC
# 4; every other entry is GAMG or smoothSolver). v13 registers DIC for
# symmetric matrices only and DILU for asymmetric ones, so the preconditioner
# the dialog picks follows the solver's kind (PCG symmetric, PBiCG
# asymmetric) and, for PBiCGStab, the group's kind in this case; a GAMG
# preconditioner on GaussSeidel, registered for both, where it is unknown.
# Only a preconditioner the dialog picked moves: one the user chose, or one a
# project stores, is kept. `none` stays offered for every group.
KRYLOV_FOLLOW_GROUPS = frozenset({CLOUD_ALPHA_GROUP, "cellDisplacement",
                                  "radiation", "shock", "Phi"})
_KRYLOV_SOLVERS = ("PCG", "PBiCG", "PBiCGStab")
_REFUSED_BY_KIND = {"symmetric": "DILU", "asymmetric": "DIC"}


def _follow_case_kind(widget):
    """'symmetric' / 'asymmetric' for the group's matrix in this case, or None."""
    group = widget.group_name
    try:
        if group == CLOUD_ALPHA_GROUP:
            from foamflow.openfoam.system.fv_solution import _cloud_alpha_matrix_kind
            return {"sym": "symmetric", "asym": "asymmetric"}.get(_cloud_alpha_matrix_kind())
        if group == "radiation":
            # P1: laplacian(gamma, G) - Sp(a, G), symmetric. fvDOM: div(Ji, Ii)
            # per ray, asymmetric.
            from foamflow.coredb.models_db import ModelsDB, RadiationModel
            return {RadiationModel.P1: "symmetric",
                    RadiationModel.FVDOM: "asymmetric"}.get(ModelsDB.getRadiationModel())
        from foamflow.openfoam.system.fv_solution import _GROUP_MATRIX_KIND
        return _GROUP_MATRIX_KIND.get(group)
    except Exception:
        return None


def _precond_state(widget):
    return (widget.precondCombo.currentText(), widget.precondSmootherCombo.currentText())


def _follow_krylov_solver(widget, solver):
    from foamflow.openfoam.system.fv_solution import _SOLVER_SYMMETRY
    kind = _SOLVER_SYMMETRY.get(solver) or _follow_case_kind(widget)
    current = widget.precondCombo.currentText()
    if current != "none" and current != _REFUSED_BY_KIND.get(kind):
        return
    precond = {"symmetric": "DIC", "asymmetric": "DILU"}.get(
        kind, {"preconditioner": "GAMG", "smoother": "GaussSeidel"})
    if isinstance(precond, dict):
        widget.precondCombo.setCurrentText(precond["preconditioner"])
        widget.precondSmootherCombo.setCurrentText(precond["smoother"])
    else:
        widget.precondCombo.setCurrentText(precond)


_onSolverChanged_before_krylov_follow = SolverConfigWidget._onSolverChanged


def _onSolverChanged_krylov_follow(self):
    solver = self.solverCombo.currentText()
    if (getattr(self, "group_name", None) in KRYLOV_FOLLOW_GROUPS
            and not getattr(self, "_loading", False)
            and solver in _KRYLOV_SOLVERS
            and getattr(self, "_auto_precond", None) == _precond_state(self)):
        _follow_krylov_solver(self, solver)
        self._auto_precond = _precond_state(self)
    _onSolverChanged_before_krylov_follow(self)


SolverConfigWidget._onSolverChanged = _onSolverChanged_krylov_follow

_load_before_krylov_follow = SolverConfigWidget.load


def _load_krylov_follow(self, db, defaults=None):
    _load_before_krylov_follow(self, db, defaults)
    try:
        stored = bool(db.getValue(f"{self.xpath}/preconditioner"))
    except LookupError:
        stored = False
    self._auto_precond = None if stored else _precond_state(self)


SolverConfigWidget.load = _load_krylov_follow


# FA-RG3-1: groups whose matrix kind the equation fixes offer only that
# kind's names (OpenFOAM 13 lduMatrixSolver.C:66-90; age.C:194-199 is
# convective; cellDisplacement, Phi, alpha diffusion and the solid D are
# Laplacians). The radiation group's kind follows the model and is handled by
# _restrict_matrix_kind_offer through fv_solution.linear_solver_matrix_kinds.
_FIXED_KIND_GROUPS = {"age": "asymmetric", "cellDisplacement": "symmetric",
                      "cellMotion": "symmetric", "Phi": "symmetric",
                      "alphaDiffusion": "symmetric", "D": "symmetric"}
_FIXED_KIND_REFUSED = {"symmetric": ASYMMETRIC_ONLY_TYPE_NAMES,
                       "asymmetric": ("PCG",) + SYMMETRIC_ONLY_TYPE_NAMES}
_offered_before_fixed_kinds = _offered


def _offered(group_name, names):  # noqa: F811
    """T9-W1: the operation's offer (linear_solver_rules.offered, the v13 support table), one code path."""
    return _ls_rules().offered(group_name, names)


# FA-RG3-3: potentialFoam solves Phi under nonOrthogonalSolutionControl, which
# never sets the final iteration, so `PhiFinal` is never read (OpenFOAM 13
# potentialFoam.C:103-113; fvMatrixSolve.C:319-324; solutionControl.C:85-94).
# The Phi group has no Final rows; a stored <final> is dropped at the next OK.
NO_FINAL_GROUPS = frozenset({"Phi"})
_load_before_no_final = SolverConfigWidget.load


def _load_no_final(self, db, defaults=None):
    _load_before_no_final(self, db, defaults)
    if self.group_name not in NO_FINAL_GROUPS:
        return
    self.finalGroup.hide()
    stored = False
    for attr in dir(self):
        if not attr.startswith("final") or attr in ("finalGroup", "finalForm"):
            continue
        w = getattr(self, attr)
        if isinstance(w, QComboBox) and w.currentText():
            w.setCurrentIndex(0)
            stored = True
        elif isinstance(w, QLineEdit) and w.text():
            w.clear()
            stored = True
    if stored:
        self._dirty = True


SolverConfigWidget.load = _load_no_final


# FA-RG3-5: the Shock Solver group writes one entry for U (symmetric or
# diagonal) and the turbulence fields (asymmetric), so it offers only the
# names OpenFOAM 13 registers for both kinds, and not `diagonal`
# (shockFluid/momentumPredictor.C:45-60; lduMatrixSolver.C:52-90).
_FIXED_KIND_GROUPS["shock"] = "mixed"
_FIXED_KIND_REFUSED["mixed"] = (("PCG", "PBiCG", "diagonal") + SYMMETRIC_ONLY_TYPE_NAMES
                                + ASYMMETRIC_ONLY_TYPE_NAMES)


# --- Step E, numerics (GAP-V01-70, -71, -73, -74) ----------------------------
# lduMatrix tables of OpenFOAM 13 (git show HEAD:src/OpenFOAM/matrices/lduMatrix/...):
#   FDIC preconditioner  addsymMatrixConstructorToTable only (FDICPreconditioner.C:34-35)
#   diagonal preconditioner  sym and asym (diagonalPreconditioner.C:32-37), reads nothing
#   FDIC smoother  addsymMatrixConstructorToTable only (FDICSmoother.C:35)
#   nonBlockingGaussSeidel smoother  sym and asym (nonBlockingGaussSeidelSmoother.C:34-39)
# `_offered` already keeps the symmetric-only names (FDIC) off the convective groups; the
# per-case matrix kind (p, p_rgh, energy, alpha) is judged by _restrict_matrix_kind_offer,
# whose tables already name FDIC.
STEPE_PRECONDITIONERS = ("FDIC",)
STEPE_PRECONDITIONERS_EVERY_GROUP = ("diagonal",)
STEPE_SMOOTHERS = ("FDIC", "nonBlockingGaussSeidel")

_init_before_stepE_numerics = SolverConfigWidget.__init__


def _addMissing(combo, names):
    have = {combo.itemText(i) for i in range(combo.count())}
    combo.addItems([n for n in names if n not in have])


def _init_stepE_numerics(self, group_name, parent=None):
    _init_before_stepE_numerics(self, group_name, parent)
    preconds = _offered(group_name, list(STEPE_PRECONDITIONERS)) + list(STEPE_PRECONDITIONERS_EVERY_GROUP)
    smoothers = _offered(group_name, list(STEPE_SMOOTHERS))
    for combo in (self.precondCombo, self.finalPrecondCombo):
        _addMissing(combo, preconds)
    for combo in (self.smootherCombo, self.precondSmootherCombo, self.finalSmootherCombo):
        _addMissing(combo, smoothers)


SolverConfigWidget.__init__ = _init_stepE_numerics


# --- D12-NUM GAP-V01-69: the coupled LduMatrix SmoothSolver -------------------
# OpenFOAM 13 registers `SmoothSolver` (capital S) for the coupled vector solve
# (lduSolvers.C:47-49); it reads `smoother`, whose LduMatrix table holds
# GaussSeidel only (lduSmoothers.C:29-33), and nSweeps (SmoothSolver.C:55-59),
# and no preconditioner. The combo shows a label that cannot be read as the
# segregated smoothSolver; the stored and written name is `SmoothSolver`
# (fv_solution._with_coupled_momentum writes the coupled block).
COUPLED_SMOOTH_SOLVER = "SmoothSolver"
COUPLED_SMOOTH_SOLVER_LABEL = "Coupled smooth solver (SmoothSolver, GaussSeidel)"
COUPLED_SMOOTHER = "GaussSeidel"


def _is_coupled_smooth(text):
    return text == COUPLED_SMOOTH_SOLVER_LABEL


_init_before_coupled_smooth = SolverConfigWidget.__init__


def _init_coupled_smooth(self, group_name, parent=None):
    from PySide6.QtCore import Qt
    _init_before_coupled_smooth(self, group_name, parent)
    if group_name in COUPLED_GROUPS:
        for combo in (self.solverCombo, self.finalSolverCombo):
            _addMissing(combo, [COUPLED_SMOOTH_SOLVER_LABEL])
        self.solverCombo.setItemData(
            self.solverCombo.findText(COUPLED_SMOOTH_SOLVER_LABEL),
            self.tr("Coupled vector solve of U (type coupled) with the GaussSeidel smoother. "
                    "Not the segregated smoothSolver."), Qt.ToolTipRole)


SolverConfigWidget.__init__ = _init_coupled_smooth

_onSolverChanged_before_coupled_smooth = SolverConfigWidget._onSolverChanged


def _onSolverChanged_coupled_smooth(self):
    _onSolverChanged_before_coupled_smooth(self)
    if not _is_coupled_smooth(self.solverCombo.currentText()):
        return
    for widget, shown in ((self.precondCombo, False), (self.smootherCombo, False),
                          (self.toleranceEdit, True), (self.relTolEdit, True),
                          (self.minIterEdit, True), (self.maxIterEdit, True)):
        widget.setVisible(shown)
        self.form.labelForField(widget).setVisible(shown)
    self.precondGroup.hide()
    self.gamgGroup.hide()


SolverConfigWidget._onSolverChanged = _onSolverChanged_coupled_smooth

_updateSweepsVisibility_before_coupled_smooth = SolverConfigWidget._updateSweepsVisibility


def _updateSweepsVisibility_coupled_smooth(self, *args):
    _updateSweepsVisibility_before_coupled_smooth(self, *args)
    if not _is_coupled_smooth(self.solverCombo.currentText()):
        return
    self.sweepsGroup.setVisible(True)
    for edit, shown in ((self.nSweepsEdit, True), (self.nPreSweepsEdit, False),
                        (self.nPostSweepsEdit, False), (self.nVcyclesEdit, False)):
        edit.setVisible(shown)
        self.sweepsForm.labelForField(edit).setVisible(shown)


SolverConfigWidget._updateSweepsVisibility = _updateSweepsVisibility_coupled_smooth


_load_before_coupled_smooth = SolverConfigWidget.load


def _load_coupled_smooth(self, db, defaults=None):
    _load_before_coupled_smooth(self, db, defaults)
    if self.group_name not in COUPLED_GROUPS:
        return
    was_loading, self._loading = self._loading, True
    for combo, field in ((self.solverCombo, "solver"), (self.finalSolverCombo, "final/solver")):
        try:
            stored = db.getValue(f"{self.xpath}/{field}")
        except LookupError:
            stored = None
        if stored == COUPLED_SMOOTH_SOLVER:
            combo.setCurrentText(COUPLED_SMOOTH_SOLVER_LABEL)
    self._onSolverChanged()
    self._updateSweepsVisibility()
    self._loading = was_loading


SolverConfigWidget.load = _load_coupled_smooth


# GAP-V01-80: GAMG processor agglomeration (GAMGAgglomeration.C:252-256 reads
# processorAgglomerator from the GAMG dictionary). Only procFaces reads
# nAgglomeratingCells, and requires it (procFacesGAMGProcAgglomeration.C:226).
# GAP-V01-78: manual requires processorAgglomeration, a table of (merge level,
# processor groups) (manualGAMGProcAgglomeration.C:57, .H:30-48). Blank = not written.
GAMG_PROC_AGGLOMERATORS = ("", "masterCoarsest", "eager", "procFaces", "manual")

_init_before_proc_agglom = SolverConfigWidget.__init__


def _init_proc_agglom(self, group_name, parent=None):
    _init_before_proc_agglom(self, group_name, parent)
    self.processorAgglomeratorCombo = QComboBox()
    self.processorAgglomeratorCombo.addItems(GAMG_PROC_AGGLOMERATORS)
    self.processorAgglomeratorCombo.setObjectName(
        f'linearSolver_{group_name}_processorAgglomerator')
    self.gamgForm.addRow(self.tr("Processor Agglomerator"), self.processorAgglomeratorCombo)
    self.nAgglomeratingCellsEdit = QLineEdit()
    # Q2 (owner decision 2026-12-02): v13 reads any label (procFacesGAMGProcAgglomeration.C:226) and
    # agglomerates only while cells < nAgglomeratingCells (:211); one bound with the operation (NUMBER_BOUNDS).
    from foamflow.commands.numerics.linear_solver_rules import LABEL_MAX, LABEL_MIN
    self.nAgglomeratingCellsEdit.setValidator(QIntValidator(LABEL_MIN, LABEL_MAX, self))
    self.nAgglomeratingCellsEdit.setToolTip(self.tr(
        'Processors are agglomerated while a processor holds fewer cells than this. 0 or less: processors are '
        'never agglomerated.'))
    self.nAgglomeratingCellsEdit.setObjectName(
        f'linearSolver_{group_name}_nAgglomeratingCells')
    self.gamgForm.addRow(self.tr("nAgglomeratingCells"), self.nAgglomeratingCellsEdit)
    self.processorAgglomeratorCombo.currentIndexChanged.connect(self._markDirty)
    self.processorAgglomeratorCombo.currentIndexChanged.connect(
        lambda *_: _update_proc_agglom_visible(self))
    self.nAgglomeratingCellsEdit.textChanged.connect(self._markDirty)
    _init_manual_proc_agglom(self, group_name)
    _update_proc_agglom_visible(self)


def _init_manual_proc_agglom(self, group_name):
    from PySide6.QtWidgets import QTableWidget, QPushButton, QHeaderView
    self.processorAgglomerationBox = QWidget()
    box = QVBoxLayout(self.processorAgglomerationBox)
    box.setContentsMargins(0, 0, 0, 0)
    self.processorAgglomerationTable = QTableWidget(0, 2, self.processorAgglomerationBox)
    self.processorAgglomerationTable.setObjectName(
        f'linearSolver_{group_name}_processorAgglomeration')
    self.processorAgglomerationTable.setHorizontalHeaderLabels(
        [self.tr("Merge Level"), self.tr("Processor Groups")])
    self.processorAgglomerationTable.horizontalHeader().setSectionResizeMode(
        1, QHeaderView.ResizeMode.Stretch)
    self.processorAgglomerationTable.setToolTip(self.tr(
        "One row per merge level. Processor groups as (0 1) (3 2): each group is "
        "combined onto its first processor."))
    box.addWidget(self.processorAgglomerationTable)
    buttons = QHBoxLayout()
    addButton = QPushButton(self.tr("Add Level"))
    removeButton = QPushButton(self.tr("Remove Level"))
    buttons.addWidget(addButton)
    buttons.addWidget(removeButton)
    buttons.addStretch()
    box.addLayout(buttons)
    self.gamgForm.addRow(self.tr("Processor Agglomeration"), self.processorAgglomerationBox)
    addButton.clicked.connect(lambda *_: (self._addProcAgglomRow(), self._markDirty()))
    removeButton.clicked.connect(lambda *_: _remove_proc_agglom_row(self))
    self.processorAgglomerationTable.itemChanged.connect(
        lambda item: _proc_agglom_item_changed(self, item))


def _add_proc_agglom_row(self, level='', groups=''):
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QTableWidgetItem
    table = self.processorAgglomerationTable
    table.blockSignals(True)
    row = table.rowCount()
    table.insertRow(row)
    for column, text in enumerate((level, groups)):
        item = QTableWidgetItem(text)
        item.setData(Qt.ItemDataRole.UserRole, text)
        table.setItem(row, column, item)
    table.blockSignals(False)


SolverConfigWidget._addProcAgglomRow = _add_proc_agglom_row


def _remove_proc_agglom_row(self):
    table = self.processorAgglomerationTable
    row = table.currentRow() if table.currentRow() >= 0 else table.rowCount() - 1
    if row >= 0:
        table.removeRow(row)
        self._markDirty()


def _proc_agglom_cells(self):
    table = self.processorAgglomerationTable
    return [tuple((table.item(r, c).text().strip() if table.item(r, c) else '')
                  for c in (0, 1)) for r in range(table.rowCount())]


def _proc_agglom_item_changed(self, item):
    """Refuse a cell at entry: integers only, a merge level once, a processor
    once within its level. A refused cell goes back to its last accepted text."""
    from PySide6.QtCore import Qt
    from foamflow.openfoam.system.fv_solution import parse_processor_agglomeration
    text = item.text().strip()
    try:
        if text and item.column() == 0:
            others = [level for r, (level, _) in enumerate(_proc_agglom_cells(self))
                      if r != item.row() and level]
            parse_processor_agglomeration([(level, '(0)') for level in others + [text]])
        elif text:
            parse_processor_agglomeration([('0', text)])
    except ValueError as error:
        table = self.processorAgglomerationTable
        table.blockSignals(True)
        item.setText(item.data(Qt.ItemDataRole.UserRole) or '')
        table.blockSignals(False)
        QMessageBox.critical(self, self.tr("Input Error"), str(error))
        return
    item.setData(Qt.ItemDataRole.UserRole, item.text())
    self._markDirty()


def _update_proc_agglom_visible(widget):
    widget.gamgForm.setRowVisible(
        widget.nAgglomeratingCellsEdit,
        widget.processorAgglomeratorCombo.currentText() == "procFaces")
    widget.gamgForm.setRowVisible(
        widget.processorAgglomerationBox,
        widget.processorAgglomeratorCombo.currentText() == "manual")


SolverConfigWidget.__init__ = _init_proc_agglom

_load_before_proc_agglom = SolverConfigWidget.load


def _load_proc_agglom(self, db, defaults=None):
    _load_before_proc_agglom(self, db, defaults)
    for widget, leaf in ((self.processorAgglomeratorCombo, 'processorAgglomerator'),
                         (self.nAgglomeratingCellsEdit, 'nAgglomeratingCells')):
        try:
            value = db.getValue(f"{self.xpath}/{leaf}") or ""
        except LookupError:
            value = ""
        if isinstance(widget, QComboBox):
            widget.setCurrentText(value)
        else:
            widget.setText(value)
    from foamflow.openfoam.system.fv_solution import processor_agglomeration_rows
    try:
        stored = db.getValue(f"{self.xpath}/processorAgglomeration") or ""
    except LookupError:
        stored = ""
    self.processorAgglomerationTable.setRowCount(0)
    for level, groups in processor_agglomeration_rows(stored):
        self._addProcAgglomRow(level, groups)
    _update_proc_agglom_visible(self)


SolverConfigWidget.load = _load_proc_agglom


# RV-GEN-2 (GAP-V01-78): processor ids lie in 0..numberOfSubdomains-1 when the
# count is known (manualGAMGProcAgglomeration.C:119,133); generation checks again.
_proc_agglom_item_changed_before_range = _proc_agglom_item_changed


def _proc_agglom_item_changed(self, item):
    from PySide6.QtCore import Qt
    from foamflow.openfoam.system.fv_solution import (
        parse_processor_agglomeration, processor_agglomeration_range_error, subdomain_count)
    text = item.text().strip()
    if text and item.column() == 1:
        try:
            error = processor_agglomeration_range_error(
                parse_processor_agglomeration([('0', text)]), subdomain_count())
        except ValueError:
            error = ''      # the rules of the cell itself are refused below
        if error:
            table = self.processorAgglomerationTable
            table.blockSignals(True)
            item.setText(item.data(Qt.ItemDataRole.UserRole) or '')
            table.blockSignals(False)
            QMessageBox.critical(self, self.tr("Input Error"), error.replace('Level 0: ', ''))
            return
    return _proc_agglom_item_changed_before_range(self, item)


# FF-0380 (2026-11-18): a stored Phi <final> (never read by OpenFOAM 13, see
# FA-RG3-3 above) is still cleared from the Phi page on load, but clearing it no
# longer counts as a change of the group: an untouched OK stores nothing and the
# project is not marked modified. The stored row is dropped the next time OK
# stores the Phi group (the group is written whole, without its Final rows).
# Tail-append: _load_no_final keeps its cited lines; the two names it and the
# next wrapper call are rebound here.
_load_before_no_final_ff0380 = _load_before_no_final


def _load_before_no_final_noting_dirty(self, db, defaults=None):
    _load_before_no_final_ff0380(self, db, defaults)
    self._dirtyBeforeFinalCleared = self._dirty


def _load_no_final_not_a_change(self, db, defaults=None):
    _load_no_final(self, db, defaults)
    if self.group_name in NO_FINAL_GROUPS:
        self._dirty = getattr(self, '_dirtyBeforeFinalCleared', self._dirty)


_load_no_final_not_a_change.__wrapped__ = _load_no_final
_load_before_no_final = _load_before_no_final_noting_dirty
_load_before_coupled_smooth = _load_no_final_not_a_change



# LS-1 / LS-2 (owner answers 2026-11-19), at the tail so no cited line moves
# (FF-H712). The preconditioner combo and the final preconditioner combo list
# only the names OpenFOAM 13 runs with the chosen solver for the group's matrix
# in this case: linear_solver_rules.accepted_preconditioners, the one rule
# numerics.linear_solvers.get / set read too. Changing a solver re-filters (a
# name the new solver does not run with moves as the rules move it). A stored
# pair the filter would hide is loaded as stored (the coupled solvers' DILU
# conversion no longer runs while a group loads), stays shown, is flagged with
# the reason, and OK refuses it until it is changed.
def _ls_rules():
    from foamflow.commands.numerics import linear_solver_rules
    return linear_solver_rules


def _case_kinds(widget):
    kinds = getattr(widget, "_case_kinds", None)
    return kinds or _ls_rules().group_matrix_kinds(widget.group_name)


def _final_solver_text(widget):
    return widget.finalSolverCombo.currentText() or widget.solverCombo.currentText()


def _ready(widget):
    """The widget is built (its __init__ chain has made every control)."""
    return (getattr(widget, "finalPrecondCombo", None) is not None
            and getattr(widget, "processorAgglomerationTable", None) is not None)


def _filter_preconditioners(widget):
    """Hide the preconditioner names the rule does not accept (the shown one
    stays visible), and flag a shown pair the rule refuses."""
    if not _ready(widget):
        return
    from foamflow.view.results.workspace.input_feedback import clearInvalid, markInvalid
    rules = _ls_rules()
    group, kinds = widget.group_name, _case_kinds(widget)
    refused = rules.pair_refusal(group, widget.values(), kinds)
    for combo, key, solver in ((widget.precondCombo, "preconditioner", widget.solverCombo.currentText()),
                               (widget.finalPrecondCombo, "final_preconditioner", _final_solver_text(widget))):
        accepted = rules.accepted_preconditioners(group, solver, kinds, key)
        current = combo.currentText()
        view = combo.view()
        for i in range(combo.count()):
            name = combo.itemText(i)
            view.setRowHidden(i, accepted is not None and name not in accepted and name != current)
        if refused and refused[0] == key:
            markInvalid(combo, refused[1])
            combo._pairRefused = refused[1]
        elif getattr(combo, "_pairRefused", None):
            clearInvalid(combo)
            combo._pairRefused = None


def shown_preconditioners(widget, key="preconditioner"):
    """The names a preconditioner combo lists (its rows not hidden)."""
    combo = widget.precondCombo if key == "preconditioner" else widget.finalPrecondCombo
    view = combo.view()
    return [combo.itemText(i) for i in range(combo.count()) if not view.isRowHidden(i)]


def _move_preconditioner(widget, key, solver):
    rules = _ls_rules()
    combo = widget.precondCombo if key == "preconditioner" else widget.finalPrecondCombo
    target = rules.move_target(widget.group_name, key, solver, combo.currentText(), _case_kinds(widget))
    if target is None:
        return
    if isinstance(target, dict):
        combo.setCurrentText(target["preconditioner"])
        widget.precondSmootherCombo.setCurrentText(target["smoother"])
    else:
        combo.setCurrentText(target)


def _has_final_rows(widget):
    return widget.group_name not in ("age",) + tuple(NO_FINAL_GROUPS)


_onSolverChanged_before_pair_filter = SolverConfigWidget._onSolverChanged


def _onSolverChanged_pair_filter(self):
    if not _ready(self):
        return _onSolverChanged_before_pair_filter(self)
    loading = getattr(self, "_loading", False)
    kept = self.precondCombo.currentText()
    _onSolverChanged_before_pair_filter(self)
    if loading:
        if self.precondCombo.currentText() != kept:   # LS-2: the stored name is kept, never converted
            self.precondCombo.setCurrentText(kept)
    else:
        _move_preconditioner(self, "preconditioner", self.solverCombo.currentText())
        if _has_final_rows(self):
            _move_preconditioner(self, "final_preconditioner", _final_solver_text(self))
    _filter_preconditioners(self)


_onSolverChanged_pair_filter.__wrapped__ = _onSolverChanged_before_pair_filter
SolverConfigWidget._onSolverChanged = _onSolverChanged_pair_filter


def _onFinalSolverChanged_pair_filter(widget):
    try:
        if not getattr(widget, "_loading", False) and _has_final_rows(widget):
            _move_preconditioner(widget, "final_preconditioner", _final_solver_text(widget))
        _filter_preconditioners(widget)
    except RuntimeError:
        pass   # the widget was deleted


def _onPrecondChanged_pair_filter(widget):
    try:
        _filter_preconditioners(widget)
    except RuntimeError:
        pass


_init_before_pair_filter = SolverConfigWidget.__init__


def _init_pair_filter(self, group_name, parent=None):
    _init_before_pair_filter(self, group_name, parent)
    self.finalSolverCombo.currentIndexChanged.connect(lambda *_a: _onFinalSolverChanged_pair_filter(self))
    for combo in (self.precondCombo, self.finalPrecondCombo):
        combo.currentIndexChanged.connect(lambda *_a: _onPrecondChanged_pair_filter(self))
    _filter_preconditioners(self)


_init_pair_filter.__wrapped__ = _init_before_pair_filter
SolverConfigWidget.__init__ = _init_pair_filter

_restrict_alpha_offer_before_case_kinds = _restrict_alpha_offer


def _restrict_alpha_offer(widget, db, state=None):  # noqa: F811
    """`_restrict_alpha_offer`, then the case's matrix kinds of the group (the
    rules' ``case_matrix_kinds``, with the page's alpha state) and the filter."""
    _restrict_alpha_offer_before_case_kinds(widget, db, state)
    widget._case_kinds = _ls_rules().case_matrix_kinds(db, widget.group_name, state)
    _filter_preconditioners(widget)


_accept_changes_before_pair_refusal = LinearSolversDialog.accept_changes


def _accept_changes_refusing_pairs(self):
    """OK with no group changed still refuses a stored pair the filter hides
    (the operation is not called then, as nothing is written), by the
    operation's own check (linear_solver_rules.ok_pair_refusal). With a change,
    numerics.linear_solvers.set refuses it (every group OK writes or the store
    holds) and the dialog shows its text."""
    from PySide6.QtCore import QCoreApplication
    if any(w.isDirty() for w in self.widgets.values()):
        return _accept_changes_before_pair_refusal(self)
    rules = _ls_rules()
    db = coredb.CoreDB()
    groups = {name: (w.values(), _case_kinds(w), False) for name, w in self.widgets.items()}
    bad = rules.ok_pair_refusal(groups, {name: rules._is_stored(db, name) for name in self.widgets})
    if bad:
        names = [g for g, _label in self.groups]
        if bad[0] in names:
            self.groupList.setCurrentRow(names.index(bad[0]))
        QMessageBox.critical(self, self.tr("Input Error"),
                             QCoreApplication.translate("SolverConfigWidget", bad[2]))
        return
    return _accept_changes_before_pair_refusal(self)


_accept_changes_refusing_pairs.__wrapped__ = _accept_changes_before_pair_refusal
LinearSolversDialog.accept_changes = _accept_changes_refusing_pairs


# LS-3 (owner answer 2026-11-19): a stored symmetric-only preconditioner or
# smoother (DIC, FDIC, DICGaussSeidel) on the momentum, turbulence or scalar
# group, which these combos never offer, is loaded as stored (added to its
# combo), shown, flagged with the reason and refused at OK until it is changed
# (linear_solver_rules.kept_as_stored / smoother_refusals, the rules the
# operation reads). Changed away, the stored-only name is hidden again.
_KEPT_COMBOS = (("precondCombo", "preconditioner", "preconditioner"),
                ("smootherCombo", "smoother", "smoother"),
                ("precondSmootherCombo", "precondSmoother", "preconditionerSmoother"))
_load_before_kept_names = SolverConfigWidget.load


def _load_keeping_stored_names(self, db, defaults=None):
    _load_before_kept_names(self, db, defaults)
    rules = _ls_rules()
    was_loading, was_dirty = self._loading, self._dirty
    self._loading = True
    try:
        for attr, key, leaf in _KEPT_COMBOS:
            try:
                stored = db.getValue(f"{self.xpath}/{leaf}")
            except LookupError:
                continue
            if not rules.kept_as_stored(self.group_name, key, stored):
                continue
            combo = getattr(self, attr)
            if combo.findText(stored) < 0:
                combo.addItem(stored)
            combo.setCurrentText(stored)
    finally:
        self._loading, self._dirty = was_loading, was_dirty
    _filter_preconditioners(self)


_load_keeping_stored_names.__wrapped__ = _load_before_kept_names
SolverConfigWidget.load = _load_keeping_stored_names

_filter_preconditioners_before_smoothers = _filter_preconditioners


def _filter_preconditioners(widget):  # noqa: F811
    """`_filter_preconditioners`, then the smoother combos: a name the group's
    combo does not offer stays only while it is the shown (stored) one, and a
    shown smoother the rules refuse is flagged."""
    _filter_preconditioners_before_smoothers(widget)
    if not _ready(widget):
        return
    from foamflow.view.results.workspace.input_feedback import clearInvalid, markInvalid
    rules = _ls_rules()
    group = widget.group_name
    offered = rules.choices(group)
    refused = dict(rules.smoother_refusals(group, widget.values(), _case_kinds(widget)))
    for attr, key, _leaf in _KEPT_COMBOS[1:]:
        combo = getattr(widget, attr)
        current, view = combo.currentText(), combo.view()
        for i in range(combo.count()):
            name = combo.itemText(i)
            if name not in offered[key]:
                view.setRowHidden(i, name != current)
        if key in refused:
            markInvalid(combo, refused[key])
            combo._pairRefused = refused[key]
        elif getattr(combo, "_pairRefused", None):
            clearInvalid(combo)
            combo._pairRefused = None


_init_before_kept_names = SolverConfigWidget.__init__


def _init_kept_names(self, group_name, parent=None):
    _init_before_kept_names(self, group_name, parent)
    for combo in (self.smootherCombo, self.precondSmootherCombo):
        combo.currentIndexChanged.connect(lambda *_a: _onPrecondChanged_pair_filter(self))


_init_kept_names.__wrapped__ = _init_before_kept_names
SolverConfigWidget.__init__ = _init_kept_names


# LS-4 (2026-11-19): a stored final solver, final preconditioner or final
# smoother the combo does not offer (linear_solver_rules.final_kept) is loaded
# as stored instead of the combo's default (which OK then wrote over it), shown,
# flagged when OpenFOAM 13 does not run it (final_refusals / the pair rule) and
# refused at OK until it is changed; changed away, it is hidden again.
_FINAL_KEPT_COMBOS = (("finalSolverCombo", "final_solver", "final/solver"),
                      ("finalPrecondCombo", "final_preconditioner", "final/preconditioner"),
                      ("finalSmootherCombo", "final_smoother", "final/smoother"))
_load_before_final_names = SolverConfigWidget.load


def _load_keeping_final_names(self, db, defaults=None):
    _load_before_final_names(self, db, defaults)
    rules = _ls_rules()
    was_loading, was_dirty = self._loading, self._dirty
    self._loading = True
    try:
        for attr, key, leaf in _FINAL_KEPT_COMBOS:
            try:
                stored = db.getValue(f"{self.xpath}/{leaf}")
            except LookupError:
                continue
            if not rules.final_kept(self.group_name, key, stored):
                continue
            combo = getattr(self, attr)
            if combo.findText(stored) < 0:
                combo.addItem(stored)
            combo.setCurrentText(stored)
    finally:
        self._loading, self._dirty = was_loading, was_dirty
    _filter_preconditioners(self)


_load_keeping_final_names.__wrapped__ = _load_before_final_names
SolverConfigWidget.load = _load_keeping_final_names

_filter_preconditioners_before_finals = _filter_preconditioners


def _filter_preconditioners(widget):  # noqa: F811
    """`_filter_preconditioners`, then the final solver and final smoother
    combos: a name the combo does not offer stays only while it is the shown
    (stored) one, and a shown one the rules refuse is flagged."""
    _filter_preconditioners_before_finals(widget)
    if not _ready(widget):
        return
    from foamflow.view.results.workspace.input_feedback import clearInvalid, markInvalid
    rules = _ls_rules()
    offered = rules.choices(widget.group_name)
    refused = dict(rules.final_refusals(widget.group_name, widget.values(), _case_kinds(widget)))
    for attr, key in (("finalSolverCombo", "final_solver"), ("finalSmootherCombo", "final_smoother")):
        combo = getattr(widget, attr)
        current, view = combo.currentText(), combo.view()
        for i in range(combo.count()):
            name = combo.itemText(i)
            if name not in offered[key] and rules.final_kept(widget.group_name, key, name):
                view.setRowHidden(i, name != current)
        if key in refused:
            markInvalid(combo, refused[key])
            combo._pairRefused = refused[key]
        elif getattr(combo, "_pairRefused", None):
            clearInvalid(combo)
            combo._pairRefused = None


_init_before_final_names = SolverConfigWidget.__init__


def _init_final_names(self, group_name, parent=None):
    _init_before_final_names(self, group_name, parent)
    self.finalSmootherCombo.currentIndexChanged.connect(lambda *_a: _onPrecondChanged_pair_filter(self))


_init_final_names.__wrapped__ = _init_before_final_names
SolverConfigWidget.__init__ = _init_final_names


# LS-5 (2026-11-19). (1) DILUGaussSeidel is offered as a smoother wherever DILU
# is: OpenFOAM 13 registers it for asymmetric matrices only
# (src/OpenFOAM/matrices/lduMatrix/smoothers/DILUGaussSeidel/DILUGaussSeidelSmoother.C:34-36);
# `_offered` keeps it off the symmetric-only groups and the case's table
# disables it for a symmetric matrix (linear_solver_rules.STEPE_SMOOTHERS).
STEPE_SMOOTHERS = STEPE_SMOOTHERS + ("DILUGaussSeidel",)

# (2) A stored base solver, preconditioner, smoother or GAMG preconditioner
# smoother the combo cannot load (linear_solver_rules.base_kept) is loaded as
# stored instead of the combo's default, shown, flagged when OpenFOAM 13 does
# not run it (base_refusals / the pair rule) and refused at OK until it is
# changed; changed away, it is hidden again.
_BASE_KEPT_COMBOS = (("solverCombo", "solver", "solver"),
                     ("precondCombo", "preconditioner", "preconditioner"),
                     ("smootherCombo", "smoother", "smoother"),
                     ("precondSmootherCombo", "precondSmoother", "preconditionerSmoother"))
_load_before_base_names = SolverConfigWidget.load


def _load_keeping_base_names(self, db, defaults=None):
    """(2), then FF-0379: opening is not a change. The legacy names shown as
    the writer emits them and the processor agglomeration controls set after
    the base load no longer mark the group changed: an untouched OK stores
    nothing."""
    _load_before_base_names(self, db, defaults)
    rules = _ls_rules()
    was_loading = self._loading
    self._loading = True
    try:
        for attr, key, leaf in _BASE_KEPT_COMBOS:
            try:
                stored = db.getValue(f"{self.xpath}/{leaf}")
            except LookupError:
                continue
            if not rules.base_kept(self.group_name, key, stored):
                continue
            combo = getattr(self, attr)
            if combo.findText(stored) < 0:
                combo.addItem(stored)
            combo.setCurrentText(stored)
    finally:
        self._loading = was_loading
    self._dirty = False
    _filter_preconditioners(self)


_load_keeping_base_names.__wrapped__ = _load_before_base_names
SolverConfigWidget.load = _load_keeping_base_names

_filter_preconditioners_before_base = _filter_preconditioners


def _filter_preconditioners(widget):  # noqa: F811
    """`_filter_preconditioners`, then the base combos: a kept name stays only
    while it is the shown (stored) one, and a shown solver or smoother the
    rules refuse is flagged (a kept preconditioner by the pair rule above)."""
    _filter_preconditioners_before_base(widget)
    if not _ready(widget):
        return
    from foamflow.view.results.workspace.input_feedback import clearInvalid, markInvalid
    rules = _ls_rules()
    group = widget.group_name
    offered = rules.choices(group)
    refused = dict(rules.base_refusals(group, widget.values(), _case_kinds(widget)))
    for attr, key, _leaf in _BASE_KEPT_COMBOS:
        combo = getattr(widget, attr)
        current, view = combo.currentText(), combo.view()
        for i in range(combo.count()):
            name = combo.itemText(i)
            if name not in offered[key] and rules.base_kept(group, key, name):
                view.setRowHidden(i, name != current)
        if key == "preconditioner":
            continue
        if key in refused:
            markInvalid(combo, refused[key])
            combo._pairRefused = refused[key]
        elif key == "solver" and getattr(combo, "_pairRefused", None):
            clearInvalid(combo)
            combo._pairRefused = None


_init_before_base_names = SolverConfigWidget.__init__


def _init_base_names(self, group_name, parent=None):
    _init_before_base_names(self, group_name, parent)
    self.solverCombo.currentIndexChanged.connect(lambda *_a: _onPrecondChanged_pair_filter(self))


_init_base_names.__wrapped__ = _init_before_base_names
SolverConfigWidget.__init__ = _init_base_names

# FF-0379: the case's offer (`_apply_alpha_offer`) shows a stored name the
# group's matrix refuses as its counterpart, the name the writer emits (its
# reported conversion); the move is no longer a change of the group.
_apply_alpha_offer_marking_changed = _apply_alpha_offer


def _apply_alpha_offer(widget, db, table, reason):  # noqa: F811
    was = getattr(widget, "_dirty", False)
    _apply_alpha_offer_marking_changed(widget, db, table, reason)
    widget._dirty = was


_apply_alpha_offer.__wrapped__ = _apply_alpha_offer_marking_changed


# FF-0381 (2026-11-19): processorAgglomerator / nAgglomeratingCells / the manual
# table are read by a GAMG preconditioner too: GAMGPreconditioner.C:42-56 builds
# its GAMGSolver from the preconditioner dictionary, GAMGSolver.C:78 builds the
# agglomeration from it and GAMGAgglomeration.C:252-256 reads processorAgglomerator
# there; the writer puts them in that dictionary (fv_solution._with_sweep_counts).
# The rows were hidden with the rest of the GAMG box under a Krylov solver while
# OK wrote them. The box is now shown for a GAMG preconditioner with the
# processor agglomeration rows only (cacheAgglomeration, nCellsInCoarsestLevel,
# agglomerator and mergeLevels are written for the GAMG solver alone).
_GAMG_SOLVER_ONLY_ROWS = ("cacheAgglomerationCombo", "nCellsCoarsestEdit", "agglomeratorEdit", "mergeLevelsEdit")


def _sync_gamg_box(widget):
    if getattr(widget, "processorAgglomerationTable", None) is None:
        return
    solver = widget.solverCombo.currentText()
    precond_gamg = solver in ("PCG", "PBiCG", "PBiCGStab") and widget.precondCombo.currentText() == "GAMG"
    widget.gamgGroup.setVisible(solver == "GAMG" or precond_gamg)
    for attr in _GAMG_SOLVER_ONLY_ROWS:
        widget.gamgForm.setRowVisible(getattr(widget, attr), solver == "GAMG")
    _update_proc_agglom_visible(widget)


_onSolverChanged_before_gamg_box = SolverConfigWidget._onSolverChanged


def _onSolverChanged_gamg_box(self):
    _onSolverChanged_before_gamg_box(self)
    _sync_gamg_box(self)


_onSolverChanged_gamg_box.__wrapped__ = _onSolverChanged_before_gamg_box
SolverConfigWidget._onSolverChanged = _onSolverChanged_gamg_box
_updateSweepsVisibility_before_gamg_box = SolverConfigWidget._updateSweepsVisibility


def _updateSweepsVisibility_gamg_box(self, *args):
    _updateSweepsVisibility_before_gamg_box(self, *args)
    _sync_gamg_box(self)


_updateSweepsVisibility_gamg_box.__wrapped__ = _updateSweepsVisibility_before_gamg_box
SolverConfigWidget._updateSweepsVisibility = _updateSweepsVisibility_gamg_box


# LS-6 (2026-11-19): a GAMG preconditioner reads nCellsInCoarsestLevel
# (GAMGAgglomeration.C:243-245, default 10), agglomerator (GAMGAgglomeration.C:302,
# default faceAreaPair) and mergeLevels (pairGAMGAgglomeration.C:46, default 1)
# from its own dictionary (GAMGPreconditioner.C:42-56, GAMGSolver.C:78), so their
# rows show for it as for the GAMG solver and OK stores them
# (linear_solver_rules._base_element); the writer puts them in the preconditioner
# dictionary. cacheAgglomeration stays the GAMG solver's row. An empty box is not
# written; its placeholder shows the v13 default that then holds.
_GAMG_SOLVER_ONLY_ROWS = ("cacheAgglomerationCombo",)
_sync_gamg_box_before_precond_agglomeration = _sync_gamg_box


def _sync_gamg_box(widget):  # noqa: F811
    _sync_gamg_box_before_precond_agglomeration(widget)
    from foamflow.commands.numerics.linear_solver_rules import GAMG_AGGLOMERATION_DEFAULTS
    for attr, key in (("nCellsCoarsestEdit", "nCellsInCoarsestLevel"), ("mergeLevelsEdit", "mergeLevels")):
        edit = getattr(widget, attr, None)
        if edit is not None and not edit.placeholderText():
            edit.setPlaceholderText(GAMG_AGGLOMERATION_DEFAULTS[key])


_sync_gamg_box.__wrapped__ = _sync_gamg_box_before_precond_agglomeration


# LS-7 (2026-11-20, owner rule: v13 is the source of bounds, no FoamFlow caps):
# nCellsInCoarsestLevel and mergeLevels are OpenFOAM labels with no bound of v13's
# own. nCellsInCoarsestLevel (GAMGAgglomeration.C:243-245) runs at any value: at 0 or
# below, the cell count never stops the coarsening (GAMGAgglomeration.C:214) and it
# ends where a level no longer coarsens. mergeLevels (pairGAMGAgglomeration.C:46)
# runs at any value but 0 (pairGAMGAgglomerate.C:95 divides by it), which OK refuses
# with that reason (linear_solver_rules.agglomeration_refusal). The bottom-1
# validator was FoamFlow's; each box now takes any 32-bit label
# (foamflow.cfg.xsd inputLabelType).
_init_before_label_validators = SolverConfigWidget.__init__


def _init_label_validators(self, group_name, parent=None):
    _init_before_label_validators(self, group_name, parent)
    for edit in (self.nCellsCoarsestEdit, self.mergeLevelsEdit):
        edit.setValidator(QIntValidator(-2147483648, 2147483647, self))


_init_label_validators.__wrapped__ = _init_before_label_validators
SolverConfigWidget.__init__ = _init_label_validators

# T9-W1: the matrix-kind names are the operation's (linear_solver_rules, which reads them from the v13
# support table); the dialog keeps no list of its own. ALPHA_ASYMMETRIC_ONLY above is a cited line
# (FF-0029), so it is rebound here rather than replaced in place.
ALPHA_ASYMMETRIC_ONLY = _ls_rules().ALPHA_ASYMMETRIC_ONLY
_KIND_TABLES = {"asymmetric": ALPHA_SYMMETRIC_ONLY, "symmetric": ALPHA_ASYMMETRIC_ONLY}


# FF-0766 / FF-0803 (2026-11-30, owner rule: v13 is the source of bounds, as LS-7 above). v13 reads tolerance,
# relTol, minIter and maxIter (lduMatrixSolver.C:160-163; the GAMG preconditioner's own tolerance / relTol through
# GAMGSolver::readControls), nSweeps (smoothSolver.C:73), nPreSweeps / nPostSweeps (GAMGSolver.C:298,305) and
# nVcycles (GAMGPreconditioner.C:77) with no bound of its own. The bottom-0 validators above were FoamFlow's: each
# number box now takes any finite number, each count box any 32-bit label (foamflow.cfg.xsd inputNumberType,
# inputLabelType, optionalLabel). The operation checks the same bounds (linear_solver_rules.NUMBER_BOUNDS).
_init_before_v13_number_bounds = SolverConfigWidget.__init__


def _init_v13_number_bounds(self, group_name, parent=None):
    _init_before_v13_number_bounds(self, group_name, parent)
    for edit in (self.toleranceEdit, self.relTolEdit, self.precondTolEdit, self.precondRelTolEdit,
                 self.finalToleranceEdit, self.finalRelTolEdit, self.finalPrecondTolEdit):
        edit.setValidator(QDoubleValidator(self))
    for edit in (self.minIterEdit, self.maxIterEdit, self.finalMaxIterEdit, self.nSweepsEdit, self.nPreSweepsEdit,
                 self.nPostSweepsEdit, self.nVcyclesEdit, self.finalNPreSweepsEdit, self.finalNVcyclesEdit):
        edit.setValidator(QIntValidator(-2147483648, 2147483647, self))
    self.nSweepsEdit.setToolTip(self.tr(
        "smoothSolver sweeps between residual checks (OpenFOAM 13 default 1). A negative value runs "
        "-nSweeps sweeps with no residual check (smoothSolver.C:87-108)."))
    for edit in (self.nPreSweepsEdit, self.finalNPreSweepsEdit):
        edit.setToolTip(self.tr(
            "GAMG pre-smoothing sweeps (OpenFOAM 13 default 0, one more per coarser level, at most "
            "maxPreSweeps 4). 0 switches pre-smoothing off; a negative value also skips it on the levels where "
            "the count stays at or below 0 (GAMGSolverSolve.C:188-200)."))
    self.nPostSweepsEdit.setToolTip(self.tr(
        "GAMG post-smoothing sweeps (OpenFOAM 13 default 2, one more per coarser level, at most "
        "maxPostSweeps 4). A level whose count is 0 or less is not smoothed."))
    for edit in (self.nVcyclesEdit, self.finalNVcyclesEdit):
        edit.setToolTip(self.tr(
            "V-cycles of the GAMG preconditioner per application (OpenFOAM 13 default 2, "
            "GAMGPreconditioner.C:77). 0 or less runs no cycle."))


_init_v13_number_bounds.__wrapped__ = _init_before_v13_number_bounds
SolverConfigWidget.__init__ = _init_v13_number_bounds


# MRMP lane Z (FF-0841): the coredb alias from /numericalConditions/multiphase to a region is gone, so the MULES and
# implicitPhasePressure switches are read from the numerics of the region the page edits (conditions_rules.mp_region).
def _mrmp_numerics(xpath, db=None):
    old = NumericalDB.NUMERICAL_CONDITIONS_XPATH + "/multiphase"
    if not isinstance(xpath, str) or not xpath.startswith(old + "/"):
        return xpath
    from foamflow.commands.numerics.conditions_rules import mp_region
    from foamflow.coredb.region_db import RegionDB
    return RegionDB.multiphaseNumericsXPath(mp_region(db)) + xpath[len(old):]


# ---- GW.6 (widget decision solution/07, 2026-12-07) ------------------------------------------------
# Three columns, about 960 px: the equation list, wide enough for the full names; a 'Solver' group
# framing the base rows, with 'Final Corrector Overrides' collapsed directly under it (it opens by
# itself when an override is stored; not offered for Residence Time (age), as before); and one
# 'GAMG' box holding the GAMG preconditioner, the sweep counts, the agglomeration (with the processor
# agglomeration table) and the switches, shown only for a GAMG solver or GAMG preconditioner. The
# existing groups keep their names and their own show / hide rules (precondGroup, sweepsGroup,
# gamgGroup, gamgSwitchGroup, finalGroup); the new boxes only frame them. The sweep counts of a
# smoothSolver (nSweeps) sit under the Solver group, since no GAMG box shows then. Repeated labels
# get context; blank final-corrector boxes say they inherit. Code added at the module tail so no
# line the register cites moves.
_init_before_gw6_columns = SolverConfigWidget.__init__


def _init_gw6_columns(self, group_name, parent=None):
    _init_before_gw6_columns(self, group_name, parent)
    from foamflow.view.widgets.collapsible_group import CollapsibleGroup
    from PySide6.QtWidgets import QGroupBox, QLabel
    outer = self.layout
    # Detach with removeItem / removeWidget, not takeAt: takeAt hands the C++ item to Python, and the
    # form layout re-added below would then be freed twice (an access violation in a later dialog).
    from foamflow.view.widgets.layout_items import clearLayout
    clearLayout(outer)
    # layout_items.clearLayout: widgets removed (still parented to the dialog), sub-layouts such as
    # self.form detached with removeItem + setParent(None) so addLayout below adopts them, spacers
    # dropped; no QLayoutItem is wrapped (no bare itemAt, test_layout_items_leave_no_stale_wrappers).
    # GW.6 C3, 2026-12-08.

    self.solverGroup = QGroupBox(self.tr("Solver"), self)
    self.solverGroup.setObjectName(f'linearSolver_{group_name}_solverGroup')
    solverLayout = QVBoxLayout(self.solverGroup)
    solverLayout.addLayout(self.form)

    self.finalSection = CollapsibleGroup(self.tr("Final Corrector Overrides"),
                                         f'linearSolver_{group_name}_finalOverrides', self)
    note = QLabel(self.tr("Blank = inherit the values above with relTol 0."), self)
    note.setObjectName(f'linearSolver_{group_name}_finalNote')
    note.setWordWrap(True)
    self.finalGroup.setTitle("")
    self.finalSection.setBodyWidget(note)
    self.finalSection.setBodyWidget(self.finalGroup)

    self._middleColumn = QVBoxLayout()
    self._middleColumn.addWidget(self.solverGroup)
    self._middleColumn.addWidget(self.finalSection)
    self._middleColumn.addStretch(1)

    self.gamgBox = QGroupBox(self.tr("GAMG"), self)
    self.gamgBox.setObjectName(f'linearSolver_{group_name}_gamgBox')
    self._gamgColumn = QVBoxLayout(self.gamgBox)
    for group in (self.precondGroup, self.sweepsGroup, self.gamgGroup, self.gamgSwitchGroup):
        self._gamgColumn.addWidget(group)
    self._gamgColumn.addStretch(1)
    rightColumn = QVBoxLayout()
    rightColumn.addWidget(self.gamgBox)
    rightColumn.addStretch(1)

    columns = QHBoxLayout()
    columns.addLayout(self._middleColumn, 1)
    columns.addLayout(rightColumn, 1)
    outer.addLayout(columns)

    for edit, text in ((self.precondTolEdit, "Preconditioner tolerance"),
                       (self.precondRelTolEdit, "Preconditioner relative tolerance"),
                       (self.precondSmootherCombo, "Preconditioner smoother")):
        label = self.precondForm.labelForField(edit)
        if label is not None:
            label.setText(self.tr(text))
    for edit in (self.finalToleranceEdit, self.finalMaxIterEdit, self.finalPrecondTolEdit,
                 self.finalNPreSweepsEdit, self.finalNVcyclesEdit):
        if not edit.placeholderText():
            edit.setPlaceholderText(self.tr("inherit"))
    if not self.finalRelTolEdit.placeholderText():
        self.finalRelTolEdit.setPlaceholderText(self.tr("0 (inherit with relTol 0)"))
    _sync_gw6_columns(self)


def _sync_gw6_columns(widget):
    """Place the sweep counts and show the GAMG box / final section from the groups' own state."""
    if getattr(widget, "gamgBox", None) is None:
        return
    solver = widget.solverCombo.currentText()
    gamg = solver == "GAMG" or (solver in ("PCG", "PBiCG", "PBiCGStab")
                                and widget.precondCombo.currentText() == "GAMG")
    target = widget._gamgColumn if gamg else widget._middleColumn
    if target.indexOf(widget.sweepsGroup) < 0:
        target.insertWidget(1 if target is widget._middleColumn else 1, widget.sweepsGroup)
    shown = [g for g in (widget.precondGroup, widget.gamgGroup, widget.gamgSwitchGroup)
             if not g.isHidden()]
    if gamg and not widget.sweepsGroup.isHidden():
        shown.append(widget.sweepsGroup)
    widget.gamgBox.setVisible(bool(shown))
    widget.finalSection.setVisible(not widget.finalGroup.isHidden())


def _final_override_set(widget) -> bool:
    for attr in dir(widget):
        if not attr.startswith("final") or attr in ("finalGroup", "finalForm", "finalSection"):
            continue
        w = getattr(widget, attr, None)
        if isinstance(w, QComboBox) and w.currentText():
            return True
        if isinstance(w, QLineEdit) and w.text().strip():
            return True
    return False


def _wrapSync(name):
    before = getattr(SolverConfigWidget, name)
    # Qt passes the signal's arguments (the combo index); pass on only as many as
    # the wrapped slot takes, as a direct connection to it would.
    nargs = max(before.__code__.co_argcount - 1, 0)

    def wrapped(self, *args, **kwargs):
        result = before(self, *args[:nargs], **kwargs)
        _sync_gw6_columns(self)
        return result
    wrapped.__wrapped__ = before
    wrapped.__name__ = name
    setattr(SolverConfigWidget, name, wrapped)


for _name in ("_onSolverChanged", "_onPrecondChanged", "_updateSweepsVisibility"):
    _wrapSync(_name)

_load_before_gw6_columns = SolverConfigWidget.load


def _load_gw6_columns(self, db, defaults=None):
    result = _load_before_gw6_columns(self, db, defaults)
    _sync_gw6_columns(self)
    if getattr(self, "finalSection", None) is not None:
        self.finalSection.setCollapsed(not _final_override_set(self))
    return result


_load_gw6_columns.__wrapped__ = _load_before_gw6_columns
SolverConfigWidget.load = _load_gw6_columns
_init_gw6_columns.__wrapped__ = _init_before_gw6_columns
SolverConfigWidget.__init__ = _init_gw6_columns

_dialog_init_before_gw6_columns = LinearSolversDialog.__init__


def _dialog_init_gw6_columns(self, parent=None):
    _dialog_init_before_gw6_columns(self, parent)
    from PySide6.QtCore import Qt
    # the equation list as wide as its longest name (no clipping, no sideways bar)
    self.groupList.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    width = self.groupList.sizeHintForColumn(0) + 2 * self.groupList.frameWidth() + 24
    self.groupList.setFixedWidth(max(180, width))
    self.resize(max(self.width(), 960), max(self.height(), 560))


_dialog_init_gw6_columns.__wrapped__ = _dialog_init_before_gw6_columns
LinearSolversDialog.__init__ = _dialog_init_gw6_columns

# ---- GW.7 n1 (2026-12-10): the Region selector of a multi-region case (linear_solvers_region_panel.py). v13 reads
# `solvers` from each region's own fvSolution, so a region may state its own groups. The case groups above are its
# "All regions" entry; a single-region case builds nothing here. OK sends both in one operation call.
_dialog_init_before_regions = LinearSolversDialog.__init__


def _dialog_init_regions(self, parent=None):
    _dialog_init_before_regions(self, parent)
    from .linear_solvers_region_panel import install
    self.regionSolvers = install(self)


def _region_changes(self) -> list:
    """The regions' part of OK (numerics.linear_solvers.set ``regions``)."""
    panel = getattr(self, "regionSolvers", None)
    return panel.changes() if panel is not None else []


_accept_changes_before_regions = LinearSolversDialog.accept_changes


def _accept_changes_regions(self):
    """OK: a region's stored pair v13 does not run is refused as the case's is; after a save the page's D solver
    rows of the changed regions (Stress Analysis, the same stored element) show what was saved."""
    panel = getattr(self, "regionSolvers", None)
    if panel is None:
        return _accept_changes_before_regions(self)
    bad = panel.refusal()
    if bad:
        panel.focus(bad[0], bad[1])
        QMessageBox.critical(self, self.tr("Input Error"), bad[2])
        return None
    regions = [row["region"] for row in panel.changes()]
    result = _accept_changes_before_regions(self)
    refresh = getattr(self.parent(), "refreshRegionSolverRows", None)
    if refresh is not None and self.result() == QDialog.DialogCode.Accepted:
        refresh(regions)
    return result


_dialog_init_regions.__wrapped__ = _dialog_init_before_regions
_accept_changes_regions.__wrapped__ = _accept_changes_before_regions
LinearSolversDialog.__init__ = _dialog_init_regions
LinearSolversDialog.regionChanges = _region_changes
LinearSolversDialog.accept_changes = _accept_changes_regions

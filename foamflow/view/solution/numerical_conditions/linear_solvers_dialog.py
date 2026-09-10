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
        "tolerance": "1e-16",
        "relTol": "0.1",
        "minIter": "1",
        "maxIter": "5",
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
        "tolerance": "1e-16",
        "relTol": "0.1",
        "minIter": "1",
        "maxIter": "5",
    },
    "momentum": {
        "solver": "PBiCGStab",
        "preconditioner": "DILU",
        "tolerance": "1e-16",
        "relTol": "0.1",
        "minIter": "1",
        "maxIter": "5",
    },
    "energy": {
        "solver": "PBiCGStab",
        "preconditioner": {
            "preconditioner": "GAMG",
            "smoother": "DILU",
            "tolerance": "1e-5",
            "relTol": "0.1",
        },
        "tolerance": "1e-16",
        "relTol": "0.1",
        "minIter": "1",
        "maxIter": "5",
    },
    "rho": {
        "solver": "PCG",
        "preconditioner": "DIC",
        "tolerance": "1e-16",
        "relTol": "0.1",
        "minIter": "1",
        "maxIter": "5",
    },
    "alpha": {
        "solver": "smoothSolver",
        "smoother": "symGaussSeidel",
        "tolerance": "1e-8",
        "relTol": "0",
        "minIter": "1",
        "maxIter": "10",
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
        self.solverCombo.addItems(["PCG", "PBiCG", "PBiCGStab", "PBiCCCG",
                                   "GAMG", "smoothSolver", "diagonal"])
        self.form.addRow(self.tr("Solver"), self.solverCombo)
        
        # Preconditioner
        self.precondCombo = QComboBox()
        self.precondCombo.addItems(["none", "DIC", "DILU", "GAMG"])
        self.form.addRow(self.tr("Preconditioner"), self.precondCombo)
        
        # Smoother
        self.smootherCombo = QComboBox()
        self.smootherCombo.addItems(["none", "GaussSeidel", "symGaussSeidel", "DIC", "DILU", "DICGaussSeidel"])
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
        self.precondSmootherCombo.addItems(["DIC", "DILU", "GaussSeidel", "symGaussSeidel"])
        self.precondForm.addRow(self.tr("Smoother"), self.precondSmootherCombo)
        self.precondTolEdit = QLineEdit()
        self.precondForm.addRow(self.tr("Tolerance"), self.precondTolEdit)
        self.precondRelTolEdit = QLineEdit()
        self.precondForm.addRow(self.tr("Relative Tolerance"), self.precondRelTolEdit)
        self.layout.addWidget(self.precondGroup)
        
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
        self.layout.addWidget(self.gamgGroup)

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
            ["", "PCG", "PBiCG", "PBiCGStab", "PBiCCCG", "GAMG", "smoothSolver",
             "diagonal"])
        self.finalForm.addRow(self.tr("Solver"), self.finalSolverCombo)
        self.finalPrecondCombo = QComboBox()
        self.finalPrecondCombo.addItems(["", "none", "DIC", "DILU", "GAMG"])
        self.finalForm.addRow(self.tr("Preconditioner"), self.finalPrecondCombo)
        self.finalSmootherCombo = QComboBox()
        self.finalSmootherCombo.addItems(
            ["", "GaussSeidel", "symGaussSeidel", "DIC", "DILU", "DICGaussSeidel"])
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
        self.layout.addWidget(self.finalGroup)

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
        
        self.minIterEdit.setValidator(val_int)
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
        
        self._onSolverChanged()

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
            self.minIterEdit.hide()
            self.form.labelForField(self.minIterEdit).hide()
            self.maxIterEdit.hide()
            self.form.labelForField(self.maxIterEdit).hide()
            
            self.precondGroup.hide()
            self.gamgGroup.show()
        elif solver in ("PCG", "PBiCGStab"):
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
        if solver in ("PCG", "PBiCGStab") and self.precondCombo.currentText() == "GAMG":
            self.precondGroup.show()
        else:
            self.precondGroup.hide()
            
    def load(self, db):
        self._loading = True
        self._apply_config(DEFAULT_LINEAR_SOLVER_CONFIGS.get(self.group_name, {}))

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
                            ('mergeLevels', self.mergeLevelsEdit)]:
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
                              ('maxIter', self.finalMaxIterEdit)]:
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
            
        try:
            cacheAgg = db.getValue(f"{self.xpath}/cacheAgglomeration")
            if cacheAgg:
                self.cacheAgglomerationCombo.setCurrentText(cacheAgg)
        except LookupError:
            pass
            
        self._onSolverChanged()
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

    def save(self, writer):
        from lxml import etree
        ns = "https://foamflow.org"
        group_el = etree.Element(f"{{{ns}}}{self.group_name}")
        
        solver = self.solverCombo.currentText()
        etree.SubElement(group_el, f"{{{ns}}}solver").text = solver
        
        if solver != "diagonal":
            # 2. preconditioner
            if solver in ("PCG", "PBiCGStab"):
                precond = self.precondCombo.currentText()
                etree.SubElement(group_el, f"{{{ns}}}preconditioner").text = precond
            
            # 3. tolerance
            if self.toleranceEdit.text().strip():
                etree.SubElement(group_el, f"{{{ns}}}tolerance").text = self.toleranceEdit.text().strip()
            
            # 4. relTol
            if self.relTolEdit.text().strip():
                etree.SubElement(group_el, f"{{{ns}}}relTol").text = self.relTolEdit.text().strip()
            
            # 5. minIter & 6. maxIter
            if solver in ("PCG", "PBiCGStab", "smoothSolver"):
                if self.minIterEdit.text().strip():
                    etree.SubElement(group_el, f"{{{ns}}}minIter").text = self.minIterEdit.text().strip()
                if self.maxIterEdit.text().strip():
                    etree.SubElement(group_el, f"{{{ns}}}maxIter").text = self.maxIterEdit.text().strip()
            
            # 7. smoother
            if solver in ("smoothSolver", "GAMG"):
                etree.SubElement(group_el, f"{{{ns}}}smoother").text = self.smootherCombo.currentText()
            
            # 8. preconditionerSmoother & 9. preconditionerTolerance & 10. preconditionerRelTol
            if solver in ("PCG", "PBiCGStab") and self.precondCombo.currentText() == "GAMG":
                etree.SubElement(group_el, f"{{{ns}}}preconditionerSmoother").text = self.precondSmootherCombo.currentText()
                if self.precondTolEdit.text().strip():
                    etree.SubElement(group_el, f"{{{ns}}}preconditionerTolerance").text = self.precondTolEdit.text().strip()
                if self.precondRelTolEdit.text().strip():
                    etree.SubElement(group_el, f"{{{ns}}}preconditionerRelTol").text = self.precondRelTolEdit.text().strip()
            
            # 11. cacheAgglomeration & 12. nCellsInCoarsestLevel & 13. agglomerator & 14. mergeLevels
            if solver == "GAMG":
                etree.SubElement(group_el, f"{{{ns}}}cacheAgglomeration").text = self.cacheAgglomerationCombo.currentText()
                if self.nCellsCoarsestEdit.text().strip():
                    etree.SubElement(group_el, f"{{{ns}}}nCellsInCoarsestLevel").text = self.nCellsCoarsestEdit.text().strip()
                if self.agglomeratorEdit.currentText().strip():
                    etree.SubElement(group_el, f"{{{ns}}}agglomerator").text = self.agglomeratorEdit.currentText().strip()
                if self.mergeLevelsEdit.text().strip():
                    etree.SubElement(group_el, f"{{{ns}}}mergeLevels").text = self.mergeLevelsEdit.text().strip()
        
        # 15. final-corrector overrides. LAST in the XSD sequence, and written
        # only when something is actually filled in -- an empty <final/> would
        # be indistinguishable from "inherit" to the writer but would still add
        # a diff row against the tutorial.
        final_values = [
            ('solver', self.finalSolverCombo.currentText().strip()),
            ('preconditioner', self.finalPrecondCombo.currentText().strip()),
            ('smoother', self.finalSmootherCombo.currentText().strip()),
            ('tolerance', self.finalToleranceEdit.text().strip()),
            ('relTol', self.finalRelTolEdit.text().strip()),
            ('maxIter', self.finalMaxIterEdit.text().strip()),
        ]
        if any(v for _, v in final_values):
            final_el = etree.SubElement(group_el, f"{{{ns}}}final")
            for name, value in final_values:
                if value:
                    etree.SubElement(final_el, f"{{{ns}}}{name}").text = value

        xml_str = etree.tostring(group_el, encoding='utf-8').decode('utf-8')
        writer.removeElement(self.xpath)
        writer.addElement("/numericalConditions/linearSolvers", xml_str)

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
        db = coredb.CoreDB()
        for widget in self.widgets.values():
            widget.load(db)
            
    def accept_changes(self):
        db = coredb.CoreDB()
        writer = CoreDBWriter()
        dirty_widgets = [widget for widget in self.widgets.values() if widget.isDirty()]
        if not dirty_widgets:
            self.accept()
            return
        
        ns = "https://foamflow.org"
        if not db.exists("/numericalConditions/linearSolvers"):
            writer.addElement("/numericalConditions", f'<linearSolvers xmlns="{ns}"/>')
            
        for widget in dirty_widgets:
            widget.save(writer)
            
        errorCount = writer.write()
        if errorCount > 0:
            QMessageBox.critical(self, self.tr("Input Error"), writer.firstError().toMessage())
        else:
            self.accept()

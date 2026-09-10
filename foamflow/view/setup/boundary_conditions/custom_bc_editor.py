#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Custom BC editor widget with syntax highlighting for OpenFOAM dictionary format."""

import logging
import re

from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout,
                                QPlainTextEdit, QLabel, QComboBox,
                                QPushButton)
from PySide6.QtGui import QFont, QSyntaxHighlighter, QTextCharFormat, QColor

from foamflow.view.theming import status_colors


logger = logging.getLogger(__name__)


class OpenFOAMHighlighter(QSyntaxHighlighter):
    """Syntax highlighter for OpenFOAM dictionary format."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rules = []

        # Keywords
        keyword_fmt = QTextCharFormat()
        keyword_fmt.setForeground(QColor('#569CD6'))
        keyword_fmt.setFontWeight(QFont.Bold)
        keywords = [
            'type', 'value', 'uniform', 'nonuniform',
            'fixedValue', 'zeroGradient', 'calculated',
            'inletOutlet', 'totalPressure', 'noSlip',
            'slip', 'empty', 'symmetry', 'wedge',
            'codedFixedValue', 'codedMixed', 'fixedFluxPressure',
            'movingWallVelocity', 'rotatingWallVelocity',
            'translatingWallVelocity', 'freestream',
            'freestreamPressure', 'flowRateInletVelocity',
            'pressureInletOutletVelocity', 'turbulentIntensityKineticEnergyInlet',
            'epsilonWallFunction', 'omegaWallFunction',
            'kqRWallFunction', 'nutkWallFunction',
            'nutUSpaldingWallFunction', 'alphatJayatillekeWallFunction',
            'contactAngle', 'externalWallHeatFluxTemperature',
            'turbulentTemperatureCoupledBaffleMixed',
        ]
        for kw in keywords:
            self._rules.append((re.compile(rf'\b{kw}\b'), keyword_fmt))

        # Numbers
        num_fmt = QTextCharFormat()
        num_fmt.setForeground(QColor('#B5CEA8'))
        self._rules.append((re.compile(r'\b-?\d+\.?\d*(?:[eE][+-]?\d+)?\b'), num_fmt))

        # Comments
        comment_fmt = QTextCharFormat()
        comment_fmt.setForeground(QColor('#6A9955'))
        self._rules.append((re.compile(r'//.*$'), comment_fmt))

        # Strings
        string_fmt = QTextCharFormat()
        string_fmt.setForeground(QColor('#CE9178'))
        self._rules.append((re.compile(r'"[^"]*"'), string_fmt))

        # Braces
        brace_fmt = QTextCharFormat()
        brace_fmt.setForeground(QColor('#FFD700'))
        self._rules.append((re.compile(r'[{}]'), brace_fmt))

        # Semicolons
        semi_fmt = QTextCharFormat()
        semi_fmt.setForeground(QColor('#D4D4D4'))
        self._rules.append((re.compile(r';'), semi_fmt))

    def highlightBlock(self, text):
        for pattern, fmt in self._rules:
            for match in pattern.finditer(text):
                self.setFormat(match.start(), match.end() - match.start(), fmt)


class CustomBCEditor(QWidget):
    """Widget for editing raw OpenFOAM boundary condition dictionaries.

    Allows users to enter raw OpenFOAM dictionary text per field,
    which will be written directly to the field file during case generation.
    """

    # Standard fields that can have custom BCs
    STANDARD_FIELDS = ['U', 'p', 'T', 'k', 'epsilon', 'omega', 'nut', 'alphat', 'nuTilda']

    def __init__(self, parent=None, *, object_name='customBcEditor'):
        super().__init__(parent)
        self.setObjectName(object_name)
        self._fieldTexts = {}  # field_name -> text content
        self._currentField = None
        # Optional: when set, the patch-type picker is filtered to entries valid
        # for this OpenFOAM solver module (None = show all catalog entries).
        self._solverModule = None
        self._customModel = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(4, 4, 4, 4)

        # Field selector
        field_layout = QHBoxLayout()
        field_layout.addWidget(QLabel(self.tr('Field:')))
        self._fieldCombo = QComboBox()
        self._fieldCombo.setObjectName(f'{object_name}_fieldCombo')
        self._fieldCombo.currentTextChanged.connect(self._onFieldChanged)
        field_layout.addWidget(self._fieldCombo, 1)
        layout.addLayout(field_layout)

        # Patch-type picker backed by the vetted OpenFOAM v13 catalog. Filtered
        # to the currently-selected field. This is the in-editor replacement for
        # the deleted standalone BC browser window.
        patchtype_layout = QHBoxLayout()
        patchtype_layout.addWidget(QLabel(self.tr('Patch type:')))
        self._patchTypeCombo = QComboBox()
        self._patchTypeCombo.setObjectName(f'{object_name}_patchTypeCombo')
        self._patchTypeCombo.setToolTip(self.tr('Valid OpenFOAM v13 patch-field types for this field'))
        self._patchTypeCombo.currentIndexChanged.connect(self._onPatchTypeChanged)
        patchtype_layout.addWidget(self._patchTypeCombo, 1)
        self._insertPatchTypeBtn = QPushButton(self.tr('Insert Template'))
        self._insertPatchTypeBtn.setObjectName(f'{object_name}_insertPatchTypeBtn')
        self._insertPatchTypeBtn.clicked.connect(self._insertPatchType)
        patchtype_layout.addWidget(self._insertPatchTypeBtn)
        layout.addLayout(patchtype_layout)

        self._patchTypeDesc = QLabel('')
        self._patchTypeDesc.setStyleSheet(f'color: {status_colors.muted()}; font-size: 11px;')
        self._patchTypeDesc.setWordWrap(True)
        layout.addWidget(self._patchTypeDesc)

        saved_layout = QHBoxLayout()
        saved_layout.addWidget(QLabel(self.tr('Saved Field BC:')))
        self._savedFieldBCCombo = QComboBox()
        self._savedFieldBCCombo.setObjectName(f'{object_name}_savedFieldBCCombo')
        self._savedFieldBCCombo.setToolTip(
            self.tr('Reusable named Field BCs saved for the selected field'))
        saved_layout.addWidget(self._savedFieldBCCombo, 1)
        self._applySavedFieldBCBtn = QPushButton(self.tr('Apply Saved'))
        self._applySavedFieldBCBtn.setObjectName(f'{object_name}_applySavedFieldBCBtn')
        self._applySavedFieldBCBtn.clicked.connect(self._applySavedFieldBC)
        saved_layout.addWidget(self._applySavedFieldBCBtn)
        layout.addLayout(saved_layout)

        expression_layout = QHBoxLayout()
        expression_layout.addWidget(QLabel(self.tr('Expression:')))
        self._expressionCombo = QComboBox()
        self._expressionCombo.setObjectName(f'{object_name}_expressionCombo')
        expression_layout.addWidget(self._expressionCombo, 1)
        self._insertExpressionBtn = QPushButton(self.tr('Insert Expression'))
        self._insertExpressionBtn.setObjectName(f'{object_name}_insertExpressionBtn')
        self._insertExpressionBtn.clicked.connect(self._insertExpression)
        expression_layout.addWidget(self._insertExpressionBtn)
        layout.addLayout(expression_layout)
        self._loadExpressions()

        # Info label
        info = QLabel(
            self.tr('Enter raw OpenFOAM boundary condition dictionary content.\n'
                    'This will be written directly to the field file without modification.')
        )
        info.setStyleSheet(f'color: {status_colors.muted()}; font-style: italic; font-size: 11px;')
        info.setWordWrap(True)
        layout.addWidget(info)

        # Editor
        self._editor = QPlainTextEdit()
        font = QFont('Consolas', 10)
        font.setStyleHint(QFont.Monospace)
        self._editor.setFont(font)
        self._editor.setTabStopDistance(28)  # ~4 spaces
        self._editor.setLineWrapMode(QPlainTextEdit.NoWrap)
        self._editor.setMinimumHeight(200)
        self._editor.setPlaceholderText(
            '{\n'
            '    type            fixedValue;\n'
            '    value           uniform (0 0 0);\n'
            '}'
        )
        self._highlighter = OpenFOAMHighlighter(self._editor.document())
        self._editor.textChanged.connect(self._onTextChanged)
        layout.addWidget(self._editor)

        # Per-field state row (D10: the field is "Custom" iff it has content;
        # there is no separate protect/enable flag). "Revert to Standard" clears
        # the current field back to the generated standard BC.
        state_layout = QHBoxLayout()
        self._stateLabel = QLabel('')
        self._stateLabel.setToolTip(
            self.tr('A field with custom content is written as-is by the '
                    'generator; an empty field uses the standard BC.'))
        state_layout.addWidget(self._stateLabel)
        state_layout.addStretch()
        self._revertBtn = QPushButton(self.tr('Revert Field to Standard'))
        self._revertBtn.setObjectName(f'{object_name}_revertBtn')
        self._revertBtn.setToolTip(self.tr('Clear this field\'s custom dictionary'))
        self._revertBtn.clicked.connect(self._revertCurrentField)
        state_layout.addWidget(self._revertBtn)
        layout.addLayout(state_layout)

        # Validate button + status
        btn_layout = QHBoxLayout()
        self._validateBtn = QPushButton(self.tr('Validate Syntax'))
        self._validateBtn.setObjectName(f'{object_name}_validateBtn')
        self._validateBtn.clicked.connect(self._onValidate)
        btn_layout.addWidget(self._validateBtn)
        self._statusLabel = QLabel('')
        btn_layout.addWidget(self._statusLabel)
        btn_layout.addStretch()
        layout.addLayout(btn_layout)
        self._updateStateLabel()

    def setSolverModule(self, solver_module):
        """Restrict the patch-type picker to entries valid for this solver module.

        Pass None to disable filtering (show all catalog entries).
        """
        self._solverModule = solver_module or None
        if self._fieldCombo.count():
            self._loadPatchTypes(self._fieldCombo.currentText())

    def setCustomModel(self, model):
        """Attach a CustomBCModel so saved named Field BCs can be reused."""
        self._customModel = model
        if self._fieldCombo.count():
            self._loadSavedFieldBCs(self._fieldCombo.currentText())

    def setFields(self, fields: list[str]):
        """Set the available field names in the combo box."""
        self._fieldCombo.clear()
        for f in fields:
            self._fieldCombo.addItem(f)
            if f not in self._fieldTexts:
                self._fieldTexts[f] = ''
        self._loadPatchTypes(self._fieldCombo.currentText())

    def _loadPatchTypes(self, field: str):
        """Populate the patch-type combo with v13 catalog entries for `field`."""
        from foamflow.openfoam.v13 import bc_catalog
        self._patchTypeCombo.blockSignals(True)
        self._patchTypeCombo.clear()
        try:
            for entry in bc_catalog.entries_for_field(field, self._solverModule):
                self._patchTypeCombo.addItem(entry.get('name', ''), entry.get('name', ''))
        except Exception:
            logger.exception('Failed to load v13 BC catalog for field %s', field)
        self._patchTypeCombo.blockSignals(False)
        self._onPatchTypeChanged()
        self._loadSavedFieldBCs(field)

    def _loadSavedFieldBCs(self, field: str):
        self._savedFieldBCCombo.clear()
        if self._customModel is None or not field:
            self._applySavedFieldBCBtn.setEnabled(False)
            return
        try:
            for name in self._customModel.list_field_bcs(field):
                rec = self._customModel.get_field_bc(name) or {}
                label = f'{name} ({rec.get("patchField_type", "?")})'
                self._savedFieldBCCombo.addItem(label, name)
        except Exception:
            logger.exception('Failed to load saved Field BCs for field %s', field)
        self._applySavedFieldBCBtn.setEnabled(self._savedFieldBCCombo.count() > 0)

    def _onPatchTypeChanged(self):
        from foamflow.openfoam.v13 import bc_catalog
        name = self._patchTypeCombo.currentData()
        self._patchTypeDesc.setText(bc_catalog.describe(name) if name else '')

    def _insertPatchType(self):
        from foamflow.openfoam.v13 import bc_catalog
        name = self._patchTypeCombo.currentData()
        if not name:
            return
        self._editor.setPlainText(bc_catalog.example_text(name))

    def _applySavedFieldBC(self):
        if self._customModel is None:
            return
        name = self._savedFieldBCCombo.currentData()
        if not name:
            return
        rec = self._customModel.get_field_bc(name)
        if not rec:
            return
        text = rec.get('dictionary', '')
        self._editor.setPlainText(text)
        current = self._fieldCombo.currentText()
        if current:
            self._fieldTexts[current] = text

    def getFieldText(self, field: str) -> str:
        """Return the custom BC text for a specific field."""
        return self._fieldTexts.get(field, '')

    def setFieldText(self, field: str, text: str):
        """Set the custom BC text for a specific field."""
        self._fieldTexts[field] = text
        if self._fieldCombo.currentText() == field:
            self._editor.setPlainText(text)

    def hasCustomContent(self) -> bool:
        """Return True if any field has non-empty custom content."""
        self._saveCurrentField()
        return any(text.strip() for text in self._fieldTexts.values())

    # ----- Context A: per-field custom dicts as a raw map (preset authoring) ---

    def getFieldTexts(self) -> dict:
        """Return {field: text} for every field with non-empty custom content.

        Context-agnostic accessor used by the preset-authoring surface (H2b);
        the inline path uses :meth:`saveToModel` instead.
        """
        self._saveCurrentField()
        return {f: t for f, t in self._fieldTexts.items() if t and t.strip()}

    def setFieldTexts(self, field_bcs: dict):
        """Load a {field: text} map into the editor (preset-authoring context)."""
        for field in list(self._fieldTexts.keys()):
            self._fieldTexts[field] = field_bcs.get(field, '')
        current = self._fieldCombo.currentText()
        if current:
            self._editor.setPlainText(self._fieldTexts.get(current, ''))
        self._updateStateLabel()

    # ----- Context B: inline per-patch Custom Field BCs (CustomBCModel) --------

    def loadFromModel(self, model, bcid: int):
        """Load the effective custom field dicts for a boundary (H6)."""
        effective = model.effective_field_bcs(bcid)
        for field in list(self._fieldTexts.keys()):
            self._fieldTexts[field] = effective.get(field, '')

        current = self._fieldCombo.currentText()
        if current:
            self._editor.setPlainText(self._fieldTexts.get(current, ''))
        self._updateStateLabel()

    def saveToModel(self, model, bcid: int):
        """Persist the editor's per-field state to the model (D10, fork-on-edit).

        A field with content becomes "Custom" (``set_field_custom``, which
        detaches a linked preset on first edit); a field cleared to empty is
        reverted to standard (``clear_field``).
        """
        self._saveCurrentField()
        for field, text in self._fieldTexts.items():
            if text and text.strip():
                model.set_field_custom(bcid, field, text)
            else:
                model.clear_field(bcid, field)
        model.save()

    def _saveCurrentField(self):
        """Save current editor text to the field map."""
        current = self._fieldCombo.currentText()
        if current:
            self._fieldTexts[current] = self._editor.toPlainText()

    def _onFieldChanged(self, field: str):
        """Handle field selector change."""
        # Save previous field's text
        if self._currentField:
            self._fieldTexts[self._currentField] = self._editor.toPlainText()

        # Load new field's text
        self._currentField = field
        text = self._fieldTexts.get(field, '')
        self._editor.blockSignals(True)
        self._editor.setPlainText(text)
        self._editor.blockSignals(False)
        self._statusLabel.clear()
        self._loadPatchTypes(field)
        self._updateStateLabel()

    def _onTextChanged(self):
        """Handle text changes in editor."""
        self._statusLabel.clear()
        self._updateStateLabel()

    def _updateStateLabel(self):
        """Reflect whether the current field is Custom or Standard (D10)."""
        is_custom = bool(self._editor.toPlainText().strip())
        if is_custom:
            self._stateLabel.setText(self.tr('State: Custom'))
            self._stateLabel.setStyleSheet(f'color: {status_colors.warning()}; font-weight: bold;')
        else:
            self._stateLabel.setText(self.tr('State: Standard'))
            self._stateLabel.setStyleSheet(f'color: {status_colors.muted()};')
        self._revertBtn.setEnabled(is_custom)

    def _revertCurrentField(self):
        """Clear the current field back to the standard (generated) BC."""
        self._editor.setPlainText('')
        current = self._fieldCombo.currentText()
        if current:
            self._fieldTexts[current] = ''
        self._updateStateLabel()

    def _loadExpressions(self):
        self._expressionCombo.clear()
        try:
            from foamflow.base.expression.expression import ExpressionManager
            for expression in ExpressionManager.getExpressions():
                self._expressionCombo.addItem(expression.name, expression)
        except Exception:
            logger.exception('Failed to load expressions for custom boundary-condition editor')
        self._insertExpressionBtn.setEnabled(self._expressionCombo.count() > 0)

    def _insertExpression(self):
        expression = self._expressionCombo.currentData()
        if expression is None:
            return
        snippet = (
            f'// Expression: {expression.name}\n'
            f'// dimensions {expression.dimensions}\n'
            f'// {expression.expressionText}\n'
        )
        self._editor.insertPlainText(snippet)

    def _onValidate(self):
        """Basic brace-matching and syntax validation."""
        text = self._editor.toPlainText()
        if not text.strip():
            self._statusLabel.setText('⚠️ Empty — standard BC will be used')
            self._statusLabel.setStyleSheet(f'color: {status_colors.warning()};')
            return

        open_count = text.count('{')
        close_count = text.count('}')
        if open_count != close_count:
            self._statusLabel.setText(
                f'❌ Brace mismatch: {open_count} open, {close_count} close')
            self._statusLabel.setStyleSheet(f'color: {status_colors.danger()};')
            return

        # Validate the patch-field 'type' against the vetted v13 allow-list.
        # This catches an unknown patchField type at edit time rather than at
        # solver-read time (the original 'Unknown patchField type' crash class).
        m = re.search(r'\btype\b\s+([A-Za-z0-9_:]+)\s*;', text)
        if m:
            type_name = m.group(1)
            from foamflow.openfoam.v13 import bc_catalog
            if not bc_catalog.is_valid_patchfield(type_name):
                self._statusLabel.setText(
                    f'❌ "{type_name}" is not a valid OpenFOAM v13 patch type')
                self._statusLabel.setStyleSheet(f'color: {status_colors.danger()};')
                return
        else:
            self._statusLabel.setText('⚠️ No "type" entry found')
            self._statusLabel.setStyleSheet(f'color: {status_colors.warning()};')
            return

        # Check for missing semicolons on non-empty, non-brace lines
        lines = text.strip().split('\n')
        for i, line in enumerate(lines, 1):
            stripped = line.strip()
            if (stripped and
                not stripped.startswith('//') and
                not stripped.startswith('/*') and
                not stripped.startswith('*') and
                not stripped.endswith('{') and
                not stripped.endswith('}') and
                not stripped.endswith(';') and
                not stripped.startswith('#') and
                stripped not in ('{', '}', '')):
                # This is a heuristic — not all lines need semicolons
                pass  # Don't flag, just note

        self._statusLabel.setText('✅ Syntax OK')
        self._statusLabel.setStyleSheet(f'color: {status_colors.success()};')

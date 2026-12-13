#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Custom BC editor widget with syntax highlighting for OpenFOAM dictionary format."""

import logging
import re

import shiboken6

from PySide6.QtWidgets import (QWidget, QVBoxLayout, QHBoxLayout,
                                QPlainTextEdit, QLabel, QComboBox,
                                QPushButton)
from PySide6.QtGui import QFont, QSyntaxHighlighter, QTextCharFormat, QColor

from foamflow.view.theming import status_colors
from foamflow.view.theming.theme_manager import themeManager


logger = logging.getLogger(__name__)


# Syntax colours per theme, each at least 4.5:1 on that theme's editor background
# (bg.input: white in light, #17191d in dark).
_SYNTAX_PALETTES = {
    'light': {'keyword': '#0B5CAD', 'number': '#2F6B1F', 'comment': '#3F7A2A',
              'string': '#A3411F', 'brace': '#7A5A00', 'semicolon': '#444444'},
    'dark': {'keyword': '#569CD6', 'number': '#B5CEA8', 'comment': '#6A9955',
             'string': '#CE9178', 'brace': '#FFD700', 'semicolon': '#D4D4D4'},
}

_KEYWORDS = [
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


class OpenFOAMHighlighter(QSyntaxHighlighter):
    """Syntax highlighter for OpenFOAM dictionary format.

    The colours follow the active theme and are rebuilt on a live theme switch.
    """

    def __init__(self, parent=None):
        super().__init__(parent)
        self._rules = []
        self._buildRules()
        themeManager.themeChanged.connect(self._onThemeChanged)
        self.destroyed.connect(lambda *_, slot=self._onThemeChanged: disconnect_theme_slot(slot))  # AB1.FX1 L20

    def _disconnectTheme(self):
        try:
            themeManager.themeChanged.disconnect(self._onThemeChanged)
        except (RuntimeError, TypeError, SystemError):   # AB1.FX1 L20: a deleted receiver
            pass

    def _onThemeChanged(self, *_):
        self._buildRules()
        self.rehighlight()

    def _buildRules(self):
        palette = _SYNTAX_PALETTES.get(themeManager.resolved(), _SYNTAX_PALETTES['dark'])

        def fmt(name, bold=False):
            f = QTextCharFormat()
            f.setForeground(QColor(palette[name]))
            if bold:
                f.setFontWeight(QFont.Bold)
            return f

        keyword_fmt = fmt('keyword', bold=True)
        self._rules = [(re.compile(rf'\b{kw}\b'), keyword_fmt) for kw in _KEYWORDS]
        self._rules += [
            (re.compile(r'\b-?\d+\.?\d*(?:[eE][+-]?\d+)?\b'), fmt('number')),
            (re.compile(r'//.*$'), fmt('comment')),
            (re.compile(r'"[^"]*"'), fmt('string')),
            (re.compile(r'[{}]'), fmt('brace')),
            (re.compile(r';'), fmt('semicolon')),
        ]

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
        layout.addLayout(field_layout)   # joins while empty, then fills (layout_items.py)
        field_layout.addWidget(QLabel(self.tr('Field:')))
        self._fieldCombo = QComboBox()
        self._fieldCombo.setObjectName(f'{object_name}_fieldCombo')
        self._fieldCombo.currentTextChanged.connect(self._onFieldChanged)
        field_layout.addWidget(self._fieldCombo, 1)

        # Patch-type picker backed by the vetted OpenFOAM v13 catalog. Filtered
        # to the currently-selected field. This is the in-editor replacement for
        # the deleted standalone BC browser window.
        patchtype_layout = QHBoxLayout()
        layout.addLayout(patchtype_layout)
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

        self._patchTypeDesc = QLabel('')
        self._patchTypeDesc.setStyleSheet(f'color: {status_colors.muted()}; font-size: 11px;')
        self._patchTypeDesc.setWordWrap(True)
        layout.addWidget(self._patchTypeDesc)

        # R2-fix5 GBC: what v13 reads for the chosen type, grouped required / optional.
        from foamflow.view.setup.boundary_conditions.catalog_parameter_form import CatalogParameterForm
        self._parameterForm = CatalogParameterForm(self, object_name=f'{object_name}_parameterForm')
        layout.addWidget(self._parameterForm)

        saved_layout = QHBoxLayout()
        layout.addLayout(saved_layout)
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

        expression_layout = QHBoxLayout()
        layout.addLayout(expression_layout)
        expression_layout.addWidget(QLabel(self.tr('Expression:')))
        self._expressionCombo = QComboBox()
        self._expressionCombo.setObjectName(f'{object_name}_expressionCombo')
        expression_layout.addWidget(self._expressionCombo, 1)
        self._insertExpressionBtn = QPushButton(self.tr('Insert Expression'))
        self._insertExpressionBtn.setObjectName(f'{object_name}_insertExpressionBtn')
        self._insertExpressionBtn.clicked.connect(self._insertExpression)
        expression_layout.addWidget(self._insertExpressionBtn)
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
        themeManager.themeChanged.connect(self._onThemeChanged)
        self.destroyed.connect(lambda *_, slot=self._onThemeChanged: disconnect_theme_slot(slot))  # AB1.FX1 L20
        layout.addWidget(self._editor)

        # Per-field state row (D10: the field is "Custom" iff it has content;
        # there is no separate protect/enable flag). "Revert to Standard" clears
        # the current field back to the generated standard BC.
        state_layout = QHBoxLayout()
        layout.addLayout(state_layout)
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

        # Validate button + status
        btn_layout = QHBoxLayout()
        layout.addLayout(btn_layout)
        self._validateBtn = QPushButton(self.tr('Validate Syntax'))
        self._validateBtn.setObjectName(f'{object_name}_validateBtn')
        self._validateBtn.clicked.connect(self._onValidate)
        btn_layout.addWidget(self._validateBtn)
        self._statusLabel = QLabel('')
        btn_layout.addWidget(self._statusLabel)
        btn_layout.addStretch()
        self._buildBindingRow(layout, expression_layout)
        self._updateStateLabel()

    def setSolverModule(self, solver_module):
        """Restrict the patch-type picker to entries valid for this solver module.

        Pass None to disable filtering (show all catalog entries).
        """
        self._solverModule = solver_module or None
        if self._fieldCombo.count():
            self._loadPatchTypes(self._fieldCombo.currentText())

    def setMeshPatchType(self, patch_type):
        """Restrict the picker to types valid on this mesh patch type (None = all)."""
        self._meshPatchType = patch_type or None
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
            for entry in bc_catalog.entries_for_field(field, self._solverModule,
                                                    getattr(self, '_meshPatchType', None)):
                self._patchTypeCombo.addItem(entry.get('name', ''), entry.get('name', ''))
        except Exception:
            logger.exception('Failed to load v13 BC catalog for field %s', field)
        self._patchTypeCombo.blockSignals(False); self._parameterForm.setField(field)  # noqa: E702 FA-A79-18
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
        self._parameterForm.setType(name or '', self._fieldCombo.currentText())  # FA-A25-1
        # FA-RP1-5: a phase file's BC names that phase's alpha
        # (interstitialInletVelocityFvPatchVectorField.C:44).
        field = self._fieldCombo.currentText()
        if '.' in field and 'alpha' in self._parameterForm.requiredKeys():
            self._parameterForm.setValue('alpha', 'alpha.' + field.split('.', 1)[1])

    def _insertPatchType(self):
        from foamflow.openfoam.v13 import bc_catalog
        name = self._patchTypeCombo.currentData()
        if not name:
            return
        self._editor.setPlainText(self._parameterForm.text())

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
            rec = model.expression_binding(bcid, field) if hasattr(model, 'expression_binding') else None
            if rec is not None:
                self._bindings[field] = (effective.get(field, ''), rec)
        self.setBindingContext(bcid, getattr(model, 'case_root', None))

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
        from foamflow.commands.boundary import custom_fields
        self._saveCurrentField()
        bindings = {f: self.bindingFor(f) for f in self._fieldTexts}
        custom_fields.save_texts(model, bcid, self._fieldTexts,
                                 {f: b for f, b in bindings.items() if b is not None})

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

    def _onThemeChanged(self, *_):
        # the State label's colour is resolved when it is set; set it again
        self._updateStateLabel()

    def _disconnectTheme(self):
        try:
            themeManager.themeChanged.disconnect(self._onThemeChanged)
        except (RuntimeError, TypeError, SystemError):   # AB1.FX1 L20: a deleted receiver
            pass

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
        self._insertExpressionBtn.setVisible(self._expressionCombo.count() > 0)

    def _insertExpression(self):
        """Bind the selected saved expression to the current field (executable, D-5).

        Replaces the old comment-only insert: the expression is validated in
        the patch context and compiled to a ``codedFixedValue`` entry that the
        generator writes; any refusal is shown and the text is left unchanged.
        """
        expression = self._expressionCombo.currentData()
        if expression is None:
            return
        from foamflow.openfoam.boundary_conditions.boundary_expression_binding import BindingSpec
        self._bindSpec(BindingSpec(expression_id=str(expression.uuid)))

    def _onValidate(self):
        """Basic brace-matching and syntax validation (boundary.custom_types.check_text)."""
        from foamflow.commands.boundary.custom_types import check_text
        verdict = check_text(self._editor.toPlainText())
        colour = {'success': status_colors.success, 'warning': status_colors.warning,
                  'danger': status_colors.danger}[verdict['level']]
        self._statusLabel.setText(verdict['message'])
        self._statusLabel.setStyleSheet(f'color: {colour()};')

    # ----- Executable boundary-expression binding (W4 BC, API_CONTRACTS §12.2) ---

    def _buildBindingRow(self, layout, expression_layout):
        """Second binding source: an inline patch expression or a user-function call."""
        from PySide6.QtWidgets import QLineEdit
        self._bindings = {}          # field -> (generated text, binding record)
        self._bindingBcid = None
        self._bindingCaseRoot = None
        name = self.objectName()
        self._insertExpressionBtn.setText(self.tr('Bind Expression'))
        self._insertExpressionBtn.setToolTip(self.tr(
            'Bind the saved expression to this field on this patch: it is checked in the patch '
            'context (x, y, z, pos, nf, magSf, t, deltaT, patchArea, ex, ey, ez) and generated '
            'as a codedFixedValue'))
        row = QHBoxLayout()
        # after expression_layout, else at the end (indexOf: no itemAt() wrappers)
        index = layout.indexOf(expression_layout) + 1 or layout.count()
        layout.insertLayout(index, row)   # joins while empty, then fills (layout_items.py)
        self._bindLabel = QLabel(self.tr('Bind:')); row.addWidget(self._bindLabel); self._exprLayout = expression_layout  # noqa: E702
        self._bindTextEdit = QLineEdit()
        self._bindTextEdit.setObjectName(f'{name}_bindTextEdit')
        self._bindTextEdit.setPlaceholderText(self.tr('patch expression or function call, '
                                                      'e.g. 25*(y/m_)*(2-y/m_)*mps_*ex'))
        row.addWidget(self._bindTextEdit, 1)
        self._bindTextBtn = QPushButton(self.tr('Bind'))
        self._bindTextBtn.setObjectName(f'{name}_bindTextBtn')
        self._bindTextBtn.clicked.connect(self._bindText)
        row.addWidget(self._bindTextBtn)
        self._buildCheckControls(row, name)
        layout.insertWidget(index + 1, self._checkOutput); _showBinding(self, False)  # noqa: E702; FA-A37-11

    def setBindingContext(self, bcid, case_root=None):
        """The boundary (and case) a binding targets; without it binding is refused."""
        self._bindingBcid = bcid
        self._bindingCaseRoot = case_root; _showBinding(self, bcid is not None)  # noqa: E702; FA-A37-11

    def setBinding(self, field: str, text: str, record: dict):
        """Seed a field with an existing binding (its generated text + record)."""
        self.setFieldText(field, text)
        self._bindings[field] = (text, dict(record))

    def bindingFor(self, field: str):
        """The binding record of ``field`` if its text is still the generated text, else None."""
        self._saveCurrentField()
        entry = self._bindings.get(field)
        if entry is None:
            return None
        text, record = entry
        return dict(record) if self._fieldTexts.get(field, '') == text else None

    def _bindText(self):
        text = self._bindTextEdit.text().strip()
        if not text:
            self._setBindStatus(False, self.tr('Enter a patch expression or a function call.'))
            return
        from foamflow.commands.boundary.expressions import source_of_text
        from foamflow.commands.errors import ValidationFailed
        from foamflow.openfoam.boundary_conditions.boundary_expression_binding import BindingSpec
        try:    # FF-0520: boundary.expressions.plan's own rule (auto=True), and its refusal
            source = source_of_text(text)
        except ValidationFailed as e:
            err = e.errors[0]
            self._setBindStatus(False, f"{err['code']}: {err['message']}")
            return
        self._bindSpec(BindingSpec(**source))

    def _bindSpec(self, spec):
        field = self._fieldCombo.currentText()
        if not field:
            return
        if self._bindingBcid is None:
            self._setBindStatus(False, self.tr('Binding needs a boundary: open this editor from a '
                                               "boundary's Field Overrides."))
            return
        from foamflow.openfoam.boundary_conditions.boundary_expression_binding import plan_for
        try:
            plan = plan_for(self._bindingBcid, field, spec, case_root=self._bindingCaseRoot)
        except Exception as e:
            logger.exception('boundary expression planning failed')
            self._setBindStatus(False, str(e))
            return
        self._lastBindPlan = plan
        if not plan.ok:
            err = plan.errors[0]
            self._setBindStatus(False, f"{err['code']}: {err['message']}")
            return
        self._editor.setPlainText(plan.code.text)
        self._fieldTexts[field] = plan.code.text
        self._bindings[field] = (plan.code.text, dict(plan.record))
        self._setBindStatus(True, self.tr('Bound {0} on {1}: {2} ({3}, {4})').format(
            field, plan.target.patch, plan.source_text, plan.record['result_type'], plan.record['dims']))

    def _setBindStatus(self, ok: bool, message: str):
        self._statusLabel.setText(('✅ ' if ok else '❌ ') + message)
        self._statusLabel.setStyleSheet(
            f'color: {status_colors.success() if ok else status_colors.danger()};')

    # ----- Compile check (BCX-09 as a Job; W4-BC-03) ----------------------------

    def _buildCheckControls(self, row, name):
        """'Check': compile the current field's codedFixedValue on a scratch copy."""
        from PySide6.QtWidgets import QProgressBar
        self._checkJob = None
        self._checkTask = None
        self._checkRunner = None         # injection point (tests / a non-default runtime)
        self._checkBtn = QPushButton(self.tr('Check'))
        self._checkBtn.setObjectName(f'{name}_checkBtn')
        self._checkBtn.setToolTip(self.tr(
            'Compile this codedFixedValue on a scratch copy of the case (wmake). A binding is '
            'generated into the case only after it compiled at its current content.'))
        self._checkBtn.clicked.connect(self._onCheck)
        row.addWidget(self._checkBtn)
        self._checkProgress = QProgressBar()
        self._checkProgress.setObjectName(f'{name}_checkProgress')
        self._checkProgress.setRange(0, 0)          # busy: a compile has no fraction
        self._checkProgress.setMaximumWidth(90)
        self._checkProgress.setTextVisible(False)
        self._checkProgress.setVisible(False)
        row.addWidget(self._checkProgress)
        self._checkCancelBtn = QPushButton(self.tr('Cancel'))
        self._checkCancelBtn.setObjectName(f'{name}_checkCancelBtn')
        self._checkCancelBtn.setVisible(False)
        self._checkCancelBtn.clicked.connect(self._onCancelCheck)
        row.addWidget(self._checkCancelBtn)
        self._checkOutput = QPlainTextEdit()
        self._checkOutput.setObjectName(f'{name}_checkOutput')
        self._checkOutput.setReadOnly(True)
        self._checkOutput.setMaximumHeight(110)
        self._checkOutput.setVisible(False)

    def _setChecking(self, busy: bool):
        self._checkBtn.setEnabled(not busy)
        self._checkProgress.setVisible(busy)
        self._checkCancelBtn.setVisible(busy)

    def _onCheck(self):
        field = self._fieldCombo.currentText()
        self._saveCurrentField()
        text = self._fieldTexts.get(field, '') if field else ''
        if not text.strip():
            self._setBindStatus(False, self.tr('Nothing to check: the field has no custom text.'))
            return
        if self._bindingBcid is None:
            self._setBindStatus(False, self.tr('Check needs a boundary: open this editor from a '
                                               "boundary's Field Overrides."))
            return
        import asyncio
        try:
            from foamflow.services.setup_api import setup_options
            job = setup_options().boundary_expressions.compile_check(
                self._bindingBcid, field, text=text, runner=self._checkRunner)
        except Exception as e:  # noqa: BLE001 -- a typed refusal (not coded, no case, ...)
            self._showCheckResult(False, str(e), [])
            return
        self._checkJob = job
        self._checkOutput.clear()
        self._checkOutput.setVisible(False)
        self._setChecking(True)
        self._statusLabel.setText(self.tr('Compiling {0}…').format(field))
        self._statusLabel.setStyleSheet(f'color: {status_colors.muted()};')
        self._checkTask = asyncio.ensure_future(self._awaitCheck(job, field, text))

    def _onCancelCheck(self):
        if self._checkJob is not None:
            self._checkJob.cancel()

    async def _awaitCheck(self, job, field: str, text: str):
        from foamflow.services.results_api.errors import CompileError, ResultsCancelledError
        ok, lines, message, measured = False, [], '', False
        try:
            report = await job.result()
            ok, measured = bool(report.ok), True
            message = self.tr('{0} compiled ({1})').format(field, ' '.join(map(str, report.command))[:80])
        except CompileError as e:
            lines = list((getattr(e, 'details', None) or {}).get('compiler_errors') or [])
            message, measured = str(e), True
        except ResultsCancelledError:
            message = self.tr('Check cancelled')
        except Exception as e:  # noqa: BLE001 -- shown, never swallowed
            message = str(e)
        finally:
            self._checkJob = None
            if shiboken6.isValid(self):  # FF-0845: the dialog may have closed during the check
                self._setChecking(False)
        if not shiboken6.isValid(self):
            return ok
        if measured:                     # a cancelled / refused check stamps nothing
            self._recordCheck(field, text, ok)
        self._showCheckResult(ok, message, lines)
        return ok

    def _recordCheck(self, field: str, text: str, ok: bool):
        """Stamp the in-editor binding (saved with it) when it is still the checked text."""
        entry = self._bindings.get(field)
        if entry is None or entry[0] != text:
            return
        from foamflow.openfoam.boundary_conditions.boundary_expression_binding import sha256_text
        record = dict(entry[1])
        record.update(compile_ok=ok, compile_checked_sha256=sha256_text(text))
        self._bindings[field] = (text, record)

    def _showCheckResult(self, ok: bool, message: str, lines: list):
        self._setBindStatus(ok, message)
        if lines:
            self._checkOutput.setPlainText('\n'.join(lines))
            self._checkOutput.setVisible(True)
        else:
            self._checkOutput.clear()
            self._checkOutput.setVisible(False)


def _showBinding(editor, on):
    """FA-A37-11: Bind, Bind Expression and Check plan against one boundary; without a
    boundary (Manage Custom BCs) the binding rows are hidden, not offered and refused."""
    from foamflow.view.widgets.layout_items import layoutWidgets
    for w in layoutWidgets(editor._exprLayout):
        w.setVisible(on)
    for w in (editor._bindLabel, editor._bindTextEdit, editor._bindTextBtn, editor._checkBtn):
        w.setVisible(on)
    if not on:
        editor._checkOutput.setVisible(False)


# ---- AB1.FX1 (crash L20) -------------------------------------------------------------------------------------------
# The destroyed handlers above run while the receiver's C++ object is being deleted. The old handler called
# self._disconnectTheme() on that half-deleted wrapper, and PySide failed the disconnect with a SystemError
# ("returned a result with an exception set", cause RuntimeError "Internal C++ object ... already deleted") that
# escaped the (RuntimeError, TypeError) guard and ended the pytest process. The handlers now bind the slot when they
# connect and call this helper; the connection dies with its receiver anyway, so every such failure is quiet.
# Appended so no cited line moves.
def disconnect_theme_slot(slot) -> None:
    """Drop ``slot`` from themeManager.themeChanged; quiet when it is already gone."""
    try:
        themeManager.themeChanged.disconnect(slot)
    except (RuntimeError, TypeError, SystemError):
        pass

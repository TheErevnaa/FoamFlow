# -*- coding: utf-8 -*-
from __future__ import annotations

from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
)

from foamflow.base.expression.expression import ExpressionConfiguration, ExpressionManager
from foamflow.view.theming import status_colors
from foamflow.view.widgets.content_page import ContentPage
from foamflow.view.widgets.dimension_set_widget import DimensionSetWidget


class ExpressionDialog(QDialog):
    def __init__(self, parent, data: ExpressionConfiguration | None = None):
        super().__init__(parent)
        self._data = data or ExpressionConfiguration.new()
        self.setWindowTitle(self.tr('Expression'))
        self.name = QLineEdit(self._data.name, self)
        self.name.setObjectName('name')
        self.expression = QLineEdit(self._data.expressionText, self)
        self.expression.setObjectName('expression')
        self.dimensions = DimensionSetWidget(self)
        self.dimensions.setDimensionString(self._data.dimensions)
        self.fieldName = QLineEdit(self._data.fieldName, self)
        self.fieldName.setObjectName('fieldName')
        self.region = QLineEdit(self._data.region, self)
        self.region.setObjectName('region')

        form = QFormLayout()
        form.addRow(self.tr('Name'), self.name)
        form.addRow(self.tr('Expression'), self.expression)
        form.addRow(self.tr('Dimensions'), self.dimensions)
        form.addRow(self.tr('Field Name'), self.fieldName)
        form.addRow(self.tr('Region'), self.region)

        # Plan E1: inline validation status, shown beneath the editor so a
        # no-code user knows whether the expression will work before saving.
        self._status = QLabel(self)
        self._status.setWordWrap(True)

        # Plan E2: read-only preview of what OpenFOAM will receive.
        self._previewGroup = QGroupBox(self.tr('Generated OpenFOAM Output (preview)'), self)
        previewForm = QFormLayout(self._previewGroup)
        muted = f'color: {status_colors.muted()};'
        self._previewResultType = QLabel(self)
        self._previewResultType.setStyleSheet(muted)
        self._previewFieldName = QLabel(self)
        self._previewFieldName.setStyleSheet(muted)
        self._previewFoName = QLabel(self)
        self._previewFoName.setStyleSheet(muted)
        self._previewReferenced = QLabel(self)
        self._previewReferenced.setStyleSheet(muted)
        self._previewReferenced.setWordWrap(True)
        previewForm.addRow(self.tr('Result type:'), self._previewResultType)
        previewForm.addRow(self.tr('Generated field:'), self._previewFieldName)
        previewForm.addRow(self.tr('Function object:'), self._previewFoName)
        previewForm.addRow(self.tr('Referenced fields:'), self._previewReferenced)

        self._buttons = QDialogButtonBox(QDialogButtonBox.Ok | QDialogButtonBox.Cancel, self)
        self._buttons.accepted.connect(self.accept)
        self._buttons.rejected.connect(self.reject)

        layout = QVBoxLayout(self)
        layout.addLayout(form)
        layout.addWidget(self._status)
        layout.addWidget(self._previewGroup)
        layout.addWidget(self._buttons)

        # Re-validate live on any change.
        self.name.textChanged.connect(self._revalidate)
        self.expression.textChanged.connect(self._revalidate)
        self.fieldName.textChanged.connect(self._revalidate)
        self.region.textChanged.connect(self._revalidate)
        self.dimensions.dimensionChanged.connect(self._revalidate)
        self._revalidate()

    def _currentConfig(self) -> ExpressionConfiguration:
        """A throwaway config reflecting the current widget values."""
        import copy
        cfg = copy.copy(self._data)
        cfg.name = self.name.text().strip()
        cfg.expressionText = self.expression.text().strip()
        cfg.dimensions = self.dimensions.dimensionString()
        cfg.fieldName = self.fieldName.text().strip()
        cfg.region = self.region.text().strip()
        return cfg

    def validationResult(self):
        """Run parser/type/dimension validation for the current widget state."""
        from foamflow.base.expressions.validation import make_field_resolver, validate
        cfg = self._currentConfig()
        if not cfg.expressionText:
            return None, cfg
        resolver = make_field_resolver(cfg.region)
        return validate(cfg.expressionText, resolver, cfg.dimensions), cfg

    def _revalidate(self):
        from foamflow.base.expressions.ast_model import FType
        from foamflow.openfoam.function_objects.expression_resolver import (
            expression_field_name, expression_function_name,
        )
        ok_button = self._buttons.button(QDialogButtonBox.Ok)
        result, cfg = self.validationResult()

        # Name is always required.
        if not cfg.name:
            self._status.setText(self.tr('⚠ Name is required.'))
            self._status.setStyleSheet(f'color: {status_colors.danger()};')
            ok_button.setEnabled(False)
            self._clearPreview()
            return

        if result is None:
            self._status.setText(self.tr('Enter an expression to validate.'))
            self._status.setStyleSheet(f'color: {status_colors.muted()};')
            ok_button.setEnabled(False)
            self._clearPreview()
            return

        if not result.ok:
            msg = result.errors[0] if result.errors else self.tr('Invalid expression.')
            self._status.setText('✗ ' + msg)
            self._status.setStyleSheet(f'color: {status_colors.danger()};')
            ok_button.setEnabled(False)
            self._clearPreview()
            return

        type_name = {FType.SCALAR: 'scalar', FType.VECTOR: 'vector'}.get(
            result.result_type, str(result.result_type))
        status = self.tr('✓ Valid {0} expression.').format(type_name)
        if result.warnings:
            status += '  ' + result.warnings[0]
        self._status.setText(status)
        self._status.setStyleSheet(f'color: {status_colors.success()};')
        ok_button.setEnabled(True)

        self._previewResultType.setText(type_name)
        self._previewFieldName.setText(expression_field_name(cfg))
        self._previewFoName.setText(expression_function_name(cfg))
        self._previewReferenced.setText(
            ', '.join(result.referenced_fields) if result.referenced_fields else '—')

    def _clearPreview(self):
        for lbl in (self._previewResultType, self._previewFieldName,
                    self._previewFoName, self._previewReferenced):
            lbl.setText('—')

    def data(self):
        self._data.name = self.name.text().strip()
        self._data.expressionText = self.expression.text().strip()
        self._data.dimensions = self.dimensions.dimensionString()
        self._data.fieldName = self.fieldName.text().strip()
        self._data.region = self.region.text().strip()
        return self._data


class ExpressionsPage(ContentPage):
    def __init__(self, parent):
        super().__init__(parent)
        self._list = QListWidget(self)
        self._list.setObjectName('list')
        self._add = QPushButton(self.tr('Add'), self)
        self._add.setObjectName('add')
        self._edit = QPushButton(self.tr('Edit'), self)
        self._edit.setObjectName('edit')
        self._delete = QPushButton(self.tr('Delete'), self)
        self._delete.setObjectName('delete')

        buttons = QHBoxLayout()
        buttons.addWidget(self._add)
        buttons.addWidget(self._edit)
        buttons.addWidget(self._delete)
        buttons.addStretch(1)

        title = QLabel(self.tr('Expressions'), self)
        font = title.font()
        font.setPointSize(14)
        font.setBold(True)
        title.setFont(font)

        # Plan E3: use-site view — show which reports consume the selected
        # expression's field.
        self._usage = QLabel(self)
        self._usage.setWordWrap(True)
        self._usage.setStyleSheet(f'color: {status_colors.muted()};')

        layout = QVBoxLayout(self)
        layout.addWidget(title)
        layout.addWidget(self._list, 1)
        layout.addWidget(self._usage)
        layout.addLayout(buttons)

        self._add.clicked.connect(self._addExpression)
        self._edit.clicked.connect(self._editExpression)
        self._delete.clicked.connect(self._deleteExpression)
        self._list.currentItemChanged.connect(lambda *_: self._updateUsage())
        self._load()

    @staticmethod
    def _reportsUsing(expression_uuid):
        """Names of saved function-object reports referencing this expression."""
        from foamflow.base.report.report import ReportManager
        ref = str(expression_uuid)
        return [report.name for report in ReportManager.getFunctionObjectReports()
                if ref in report.expressionRefs]

    def _updateUsage(self):
        item = self._list.currentItem()
        if item is None:
            self._usage.setText('')
            return
        users = self._reportsUsing(item.data(256).uuid)
        if users:
            self._usage.setText(
                self.tr('Used by report(s): {0}').format(', '.join(users)))
        else:
            self._usage.setText(self.tr('Not used by any report.'))

    def _load(self):
        self._list.clear()
        for expression in ExpressionManager.getExpressions():
            item = QListWidgetItem(f'{expression.name}: {expression.expressionText}')
            item.setData(256, expression)
            self._list.addItem(item)
        self._updateUsage()

    def _addExpression(self):
        dialog = ExpressionDialog(self)
        if dialog.exec() == QDialog.Accepted:
            ExpressionManager.addExpression(dialog.data())
            self._load()

    def _editExpression(self):
        item = self._list.currentItem()
        if item is None:
            return
        dialog = ExpressionDialog(self, item.data(256))
        if dialog.exec() == QDialog.Accepted:
            ExpressionManager.updateExpression(dialog.data())
            self._load()

    def _deleteExpression(self):
        item = self._list.currentItem()
        if item is None:
            return
        expression = item.data(256)
        # Plan E3: guard against deleting an expression still referenced by a
        # report — deleting it would leave the report consuming a missing field.
        users = self._reportsUsing(expression.uuid)
        if users:
            from PySide6.QtWidgets import QMessageBox
            reply = QMessageBox.question(
                self, self.tr('Delete Expression'),
                self.tr('Expression "{0}" is used by report(s): {1}.\n\n'
                        'Delete anyway?').format(expression.name, ', '.join(users)),
                QMessageBox.Yes | QMessageBox.No, QMessageBox.No)
            if reply != QMessageBox.Yes:
                return
        ExpressionManager.removeExpression(expression.uuid)
        self._load()

#!/usr/bin/env python
# -*- coding: utf-8 -*-

from typing import Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget, QHBoxLayout, QPushButton, QFormLayout

from foamflow.base.base import Function1Scalar, Function1Vector, Function1ScalarRow, Function1VectorRow
from foamflow.view.widgets.batchable_float_edit import BatchableFloatEdit
from foamflow.view.widgets.piecewise_linear_dialog import PiecewiseLinearDialog
from foamflow.view.widgets.vector_widget import VectorWidget
from widgets.python_combo_box import PythonComboBox

from foamflow.base.constants import Function1Type


class EditButtonWidget(QWidget):
    clicked = Signal()

    def __init__(self, object_name):
        super().__init__()
        self.setObjectName(object_name)

        self._button = QPushButton(self.tr('Show/Edit'))
        self._button.setObjectName(f'{object_name}_button')

        self._data = None

        layout = QHBoxLayout(self)
        layout.addStretch()
        layout.addWidget(self._button)
        layout.setContentsMargins(0, 0, 0, 0)

        self._button.clicked.connect(self.clicked)

    def setData(self, data):
        self._data = data

    def data(self):
        return self._data


class Function1Widget(QWidget):
    def __init__(self, parent):
        super().__init__(parent)

        self._layout = QFormLayout(self)
        self._type = PythonComboBox(self)
        self._nameControls()

        self._inputs = {}
        self._inputRows = {}

        self._constant: Optional[BatchableFloatEdit|VectorWidget] = None

        self._dialog = None

        self._typeTexts = {
            Function1Type.CONSTANT: 'Constant',
            Function1Type.TABLE:    'Table',
            # Material saturationPressure only (saturation_models.py).
            Function1Type.ANTOINE:  'Antoine',
            Function1Type.ANTOINE_EXTENDED: 'Antoine (extended)',
        }

        self._layout.addRow(self.tr('Type'), self._type)
        self._layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        self._layout.setContentsMargins(0, 0, 0, 0)

        self._connectSignalsSlots()

    def setObjectName(self, name):
        # Same rule as VectorWidget: a reusable sub-widget must derive its
        # children's objectNames from its own, or two of them in one dialog
        # give two controls the same name and an untyped
        # `findChild(QWidget, 'type')` reaches only the first. MaterialDialog
        # carries three controls called 'type' for exactly this reason.
        super().setObjectName(name)
        self._nameControls()

    def _nameControls(self):
        base = self.objectName()
        self._type.setObjectName(f'{base}_type' if base else 'type')

    def setup(self, types):
        for t in types:
            self._type.addItem(self._typeTexts[t], t)

            if t == Function1Type.CONSTANT:
                self._constant = self._createConstantWidget()
                self._inputs[t] = self._constant
            elif t == Function1Type.TABLE:
                self._inputs[t] = EditButtonWidget(f'function1_{t.name.lower()}')
                self._inputs[t].clicked.connect(self._openTableEditDialog)
            elif t in (Function1Type.ANTOINE, Function1Type.ANTOINE_EXTENDED):
                self._inputs[t] = SaturationCoefficientsWidget(self, t, self.objectName())

            self._layout.addRow(self.tr(self._typeTexts[t]), self._inputs[t])
            self._inputRows[t] = self._inputs[t]
            self._inputs[t].hide()

        self._typeChanged()

    def setData(self, data: Function1Scalar|Function1Vector):
        if data.type in self._inputs:
            self._type.setCurrentIndex(self._type.findData(data.type))
        else:
            self._type.setCurrentIndex(0)

        if data.constant is not None:
            self._setConstantData(data.constant)

        if Function1Type.TABLE in self._inputs:
            self._inputs[Function1Type.TABLE].setData([] if data.table is None else data.table)

        for t in (Function1Type.ANTOINE, Function1Type.ANTOINE_EXTENDED):
            if t in self._inputs:
                self._inputs[t].setValues(getattr(data, 'coefficients', None) or {})

    def updateData(self, data: Function1Scalar|Function1Vector):
        data.type = self._type.currentData()

        if data.type == Function1Type.CONSTANT:
            data.constant = self._constantData()
        elif data.type in (Function1Type.ANTOINE, Function1Type.ANTOINE_EXTENDED):
            # The coefficients ride on a SaturationPressureFunction1; a plain
            # Function1Scalar cannot store them (and is never offered them).
            data.coefficients = self._inputs[data.type].values()
        else:
            data.table = self._inputs[data.type].data() or []  # FF-0245: unopened editor holds None

    def _connectSignalsSlots(self):
        self._type.currentIndexChanged.connect(self._typeChanged)

    def _typeChanged(self):
        for t, input in self._inputs.items():
            visible = t == self._type.currentData()
            if hasattr(self._layout, 'setRowVisible'):
                self._layout.setRowVisible(input, visible)
            else:
                label = self._layout.labelForField(input)
                if label is not None:
                    label.setVisible(visible)
                input.setVisible(visible)

    def _setConstantData(self, value):
        raise NotImplementedError

    def _constantData(self):
        raise NotImplementedError

    def _createConstantWidget(self):
        raise NotImplementedError

    def _openTableEditDialog(self):
        raise NotImplementedError


class Function1ScalarWidget(Function1Widget):
    def validate(self, name: str, low: Optional[float] = None,
                 high: Optional[float] = None, lowInclusive=True, highInclusive=True):
        if self._type.currentData() == Function1Type.CONSTANT:
            self._constant.validate(name=name, low=low, high=high, lowInclusive=lowInclusive, highInclusive=highInclusive)
        elif self._type.currentData() in (Function1Type.ANTOINE, Function1Type.ANTOINE_EXTENDED):
            self._inputs[self._type.currentData()].validate(name)
        elif self._type.currentData() == Function1Type.TABLE and not self._inputs[Function1Type.TABLE].data():
            # FA-A06-3/4/5: Table.C:56-62 stops on an empty table ("invalid (empty)")
            raise ValueError(self.tr('{0}: the table needs at least one row (use Show/Edit).').format(name))

    def _setConstantData(self, value):
        self._constant.setBatchableNumber(value)

    def _constantData(self):
        return self._constant.batchableNumber()

    def _createConstantWidget(self):
        return BatchableFloatEdit()

    def _openTableEditDialog(self):
        self._dialog = PiecewiseLinearDialog(
            self, self.tr('Table'), 't', '', ['v'], '',
            [[float(row.t), float(row.v)] for row in self._inputs[Function1Type.TABLE].data()])
        self._dialog.accepted.connect(self._updateTable)
        self._dialog.open()

    def _updateTable(self):
        self._inputs[Function1Type.TABLE].setData([Function1ScalarRow(*map(str, row)) for row in self._dialog.getData()])  # WB-124: text, E() rejects float


class Function1VectorWidget(Function1Widget):
    def validate(self, name: str):
        if self._type.currentData() == Function1Type.CONSTANT:
            self._constant.vector(name)
        elif self._type.currentData() == Function1Type.TABLE and not self._inputs[Function1Type.TABLE].data():
            # FA-A06-3: Table.C:56-62 stops on an empty table ("invalid (empty)")
            raise ValueError(self.tr('{0}: the table needs at least one row (use Show/Edit).').format(name))

    def _setConstantData(self, value):
        self._constant.setVector(value)

    def _constantData(self):
        # VectorWidget.vector(name) requires a name argument (used only for
        # error messages); pass an empty one for the non-validating read.
        return self._constant.vector('')

    def _createConstantWidget(self):
        return VectorWidget(self)

    def _openTableEditDialog(self):
        self._dialog = PiecewiseLinearDialog(
            self, self.tr('Table'), 't', '', ['x', 'y', 'z'], '',
            [[float(row.t), float(row.x), float(row.y), float(row.z)] for row in self._inputs[Function1Type.TABLE].data()])
        self._dialog.accepted.connect(self._updateTable)
        self._dialog.open()

    def _updateTable(self):
        self._inputs[Function1Type.TABLE].setData([Function1VectorRow(*map(str, row)) for row in self._dialog.getData()])  # WB-124


class SaturationCoefficientsWidget(QWidget):
    """Coefficient inputs of a v13 Antoine / AntoineExtended saturation model
    (saturationModels/Antoine/Antoine.C:63-69, AntoineExtended.C:55-67):
    pSat = exp(A + B/(C + T) [+ D ln T + E T^F]) Pa, T in K."""

    def __init__(self, parent, model_type, base_name=''):
        super().__init__(parent)
        from PySide6.QtWidgets import QLineEdit, QLabel
        from foamflow.base.saturation_models import COEFFICIENTS, UNITS
        self._names = COEFFICIENTS[model_type.value]
        self._model = model_type.value
        layout = QFormLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        hint = QLabel(self.tr('pSat = exp(A + B/(C + T)) Pa') if model_type == Function1Type.ANTOINE
                      else self.tr('pSat = exp(A + B/(C + T) + D ln T + E T^F) Pa'), self)
        hint.setWordWrap(True)
        layout.addRow(hint)
        self._edits = {}
        prefix = f'{base_name}_' if base_name else ''
        for name in self._names:
            edit = QLineEdit(self)
            edit.setObjectName(f'{prefix}{self._model}_{name}')
            self._edits[name] = edit
            layout.addRow(f'{name} [{UNITS[name]}]', edit)

    def setValues(self, values: dict):
        for name, edit in self._edits.items():
            value = values.get(name)
            edit.setText('' if value is None else str(value))

    def values(self) -> dict:
        return {name: edit.text().strip() for name, edit in self._edits.items()}

    def validate(self, name: str):
        from foamflow.base.saturation_models import SaturationModelError, _antoine_entries
        try:
            _antoine_entries(self._model, self.values())
        except SaturationModelError as e:
            raise ValueError(f'{name}: {e}') from None

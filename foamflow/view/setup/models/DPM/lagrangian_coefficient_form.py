# -*- coding: utf-8 -*-
from PySide6.QtCore import Signal
from PySide6.QtWidgets import QWidget, QFormLayout, QLabel, QLineEdit, QCheckBox, QComboBox

class LagrangianCoefficientForm(QWidget):
    # Step E: emitted on a user edit (not on render / set_values), so a v13 table
    # row can follow its coefficient form.
    valuesChanged = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.layout = QFormLayout(self)
        self.widgets = {}
        self._specs = {}
        self._hidden = set()
        self._quiet = False

    def render_form(self, model_metadata):
        # Clear existing form elements
        while self.layout.count():
            child = self.layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()
        self.widgets.clear()
        self._hidden = set()
        
        coefficients = model_metadata.get('coefficients', {}) or {}
        self._specs = dict(coefficients)
        for name, info in coefficients.items():
            type_ = info.get('type')
            default = info.get('default')
            label = QLabel(info.get('label') or name)
            
            if info.get('required'):
                # SMC-054: v13 has no default for this coefficient, so none is
                # shown or written; the user must enter it.
                widget = QLineEdit('')
                widget.setPlaceholderText(self.tr('required'))
                widget.setToolTip(info.get('description') or self.tr('Required: v13 has no default.'))
                label = QLabel((info.get('label') or name) + ' *')
            elif type_ == 'enum':
                # A keyword with a fixed v13 vocabulary (e.g. TAB.C:47-58
                # SMDCalculationMethod method1 | method2) is a choice, not text.
                widget = QComboBox()
                widget.addItems([str(v) for v in info.get('values') or ()])
                widget.setCurrentText(str(default))
            elif type_ == 'float':
                widget = QLineEdit(str(default))
            elif type_ == 'bool':
                widget = QCheckBox()
                widget.setChecked(bool(default))
            elif type_ == 'string':
                widget = QLineEdit(str(default))
            else:
                widget = QLineEdit(str(default))
                
            if info.get('description') and not widget.toolTip():
                widget.setToolTip(info['description'])
            self.layout.addRow(label, widget)
            self.widgets[name] = widget
            
            # Explicit object names for testing
            widget.setObjectName(f"coeff_{name}")
            widget.setProperty('required', bool(info.get('required')))
            if isinstance(widget, QLineEdit):
                widget.textEdited.connect(self._onEdited)
            elif isinstance(widget, QComboBox):
                widget.currentIndexChanged.connect(self._onEdited)
            elif isinstance(widget, QCheckBox):
                widget.toggled.connect(self._onEdited)
        self._applyShowIf()

    def _onEdited(self, *_args):
        if self._quiet:
            return
        self._applyShowIf()
        self.valuesChanged.emit()

    def _value(self, name):
        widget = self.widgets.get(name)
        if isinstance(widget, QComboBox):
            return widget.currentText()
        if isinstance(widget, QLineEdit):
            return widget.text()
        if isinstance(widget, QCheckBox):
            return widget.isChecked()
        return None

    def _applyShowIf(self):
        """Step E: a coefficient with `show_if: {other: [values]}` is shown only
        while `other` (a shown choice) holds one of the values: the keyword sets
        OpenFOAM 13 refuses together (diskInjection.C:74-89 diameter vs
        inner/outerDiameter) are never on screen together."""
        self._hidden = set()
        for name, info in self._specs.items():  # specs keep the dependency order
            cond = info.get('show_if') or {}
            shown = all(key not in self._hidden and str(self._value(key)) in [str(v) for v in values]
                        for key, values in cond.items())
            if not shown:
                self._hidden.add(name)
            if name in self.widgets:
                self.layout.setRowVisible(self.widgets[name], shown)

    def visible_values(self) -> dict:
        """Step E: the values to write -- shown rows only, choices that only pick
        a keyword set (`selector`) left out, blank text left out."""
        values = {}
        for name, widget in self.widgets.items():
            if name in self._hidden or (self._specs.get(name) or {}).get('selector'):
                continue
            value = self._value(name)
            if isinstance(value, str):
                value = value.strip()
                if not value:
                    continue
            values[name] = value
        return values

    def missing_required(self) -> list:
        """Names of required coefficients still blank."""
        return [n for n, w in self.widgets.items()
                if w.property('required') and n not in self._hidden
                and isinstance(w, QLineEdit) and not w.text().strip()]

    def get_values(self) -> dict:
        values = {}
        for name, widget in self.widgets.items():
            if isinstance(widget, QLineEdit):
                values[name] = widget.text()
            elif isinstance(widget, QComboBox):
                values[name] = widget.currentText()
            elif isinstance(widget, QCheckBox):
                values[name] = widget.isChecked()
        return values

    def set_values(self, values: dict):
        """Populate the rendered coefficient widgets from saved values (load-back)."""
        if not values:
            return
        self._quiet = True
        try:
            self._setValues(values)
        finally:
            self._quiet = False
        self._applyShowIf()

    def _setValues(self, values: dict):
        # Step E: a `selector` choice is not stored; it is read back from which of
        # its keyword sets the stored values hold.
        for name, info in self._specs.items():
            if not info.get('selector') or name in values:
                continue
            for option in info.get('values') or ():
                if any(key in values for key, other in self._specs.items()
                       if option in ((other.get('show_if') or {}).get(name) or ())):
                    self.widgets[name].setCurrentText(str(option))
                    break
        for name, widget in self.widgets.items():
            if name not in values:
                continue
            val = values[name]
            if isinstance(widget, QCheckBox):
                widget.setChecked(str(val).lower() in ('true', '1', 'yes', 'on') if not isinstance(val, bool) else val)
            elif isinstance(widget, QLineEdit):
                widget.setText(str(val))
            elif isinstance(widget, QComboBox):
                if widget.findText(str(val)) >= 0:
                    widget.setCurrentText(str(val))

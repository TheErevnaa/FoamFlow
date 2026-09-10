# -*- coding: utf-8 -*-
from PySide6.QtWidgets import QWidget, QFormLayout, QLabel, QLineEdit, QCheckBox

class LagrangianCoefficientForm(QWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.layout = QFormLayout(self)
        self.widgets = {}

    def render_form(self, model_metadata):
        # Clear existing form elements
        while self.layout.count():
            child = self.layout.takeAt(0)
            if child.widget():
                child.widget().deleteLater()
        self.widgets.clear()
        
        coefficients = model_metadata.get('coefficients', {})
        for name, info in coefficients.items():
            type_ = info.get('type')
            default = info.get('default')
            label = QLabel(name)
            
            if type_ == 'float':
                widget = QLineEdit(str(default))
            elif type_ == 'bool':
                widget = QCheckBox()
                widget.setChecked(bool(default))
            elif type_ == 'string':
                widget = QLineEdit(str(default))
            else:
                widget = QLineEdit(str(default))
                
            self.layout.addRow(label, widget)
            self.widgets[name] = widget
            
            # Explicit object names for testing
            widget.setObjectName(f"coeff_{name}")

    def get_values(self) -> dict:
        values = {}
        for name, widget in self.widgets.items():
            if isinstance(widget, QLineEdit):
                values[name] = widget.text()
            elif isinstance(widget, QCheckBox):
                values[name] = widget.isChecked()
        return values

    def set_values(self, values: dict):
        """Populate the rendered coefficient widgets from saved values (load-back)."""
        if not values:
            return
        for name, widget in self.widgets.items():
            if name not in values:
                continue
            val = values[name]
            if isinstance(widget, QCheckBox):
                widget.setChecked(str(val).lower() in ('true', '1', 'yes', 'on') if not isinstance(val, bool) else val)
            elif isinstance(widget, QLineEdit):
                widget.setText(str(val))

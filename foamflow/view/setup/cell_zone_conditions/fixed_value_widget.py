#!/usr/bin/env python
# -*- coding: utf-8 -*-

import re

from PySide6.QtWidgets import QWidget

from foamflow.coredb import coredb
from .fixed_value_widget_ui import Ui_FixedValueWidget

# The .ui child controls whose objectNames are qualified per instance (GW.7, owner decision Q4 2026-12-09).
QUALIFIED_CONTROLS = ('groupBox', 'label', 'value')


def objectNameForXpath(xpath):
    """The objectName of the FixedValueWidget that edits ``xpath``.

    Every run of characters outside [A-Za-z0-9] becomes one '_', and the ends are trimmed, so the name is a valid
    identifier, deterministic, and distinct for every distinct leaf a dialog edits. Its children are named
    ``<name>_<control>`` for each of QUALIFIED_CONTROLS.
    """
    return re.sub(r'[^0-9A-Za-z]+', '_', xpath).strip('_')


class FixedValueWidget(QWidget):
    def __init__(self, title, label, xpath):
        """Constructs a new widget for setting the fixed value of the cell zone conditions.

        Args:
            title: title of the groupBox
            label: label of the value
            xpath: xpath for the coredb
        """
        super().__init__()
        self._ui = Ui_FixedValueWidget()
        self._ui.setupUi(self)

        self._title = title
        self._xpath = xpath

        # GW.7 (owner decision Q4 2026-12-09). A dialog holds several FixedValueWidget instances (temperature,
        # turbulence, species, scalars); the .ui names identify a control only inside one instance, so the GUI
        # surface harvest kept only the first. Qualify the widget and its controls with the CoreDB leaf it edits.
        # Names only: no behaviour, layout or stored value depends on them.
        name = objectNameForXpath(xpath)
        self.setObjectName(name)
        for control in QUALIFIED_CONTROLS:
            getattr(self._ui, control).setObjectName(f'{name}_{control}')

        self._ui.groupBox.setTitle(title)
        self._ui.label.setText(label)

    def setChecked(self, checked):
        self._ui.groupBox.setChecked(checked)

    def load(self):
        db = coredb.CoreDB()
        if db.exists(self._xpath):
            self._ui.groupBox.setChecked(db.getAttribute(self._xpath, 'disabled') == 'false')
            self._ui.value.setText(db.getValue(self._xpath))
        else:
            self._ui.groupBox.setChecked(False)

    def values(self):
        """The settings of cell_zones.condition.set for this fixed value."""
        return {'enabled': self._ui.groupBox.isChecked(), 'value': self._ui.value.text()}

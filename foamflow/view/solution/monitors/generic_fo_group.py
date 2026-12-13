# -*- coding: utf-8 -*-
"""Settings form of the typed function objects (R2-fix5 KFOS, BFS-083 / BFS-084).

One group box whose rows are built from the ``generic_fo`` table: the keywords the v13 source of
the chosen type reads, nothing else.  ``read()`` returns the monitor options
``{'params', 'variant', 'itemName'}``; ``load()`` puts stored options back.
"""
from __future__ import annotations

from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QFormLayout, QGroupBox, QLabel, QLineEdit, QPlainTextEdit, QVBoxLayout, QWidget,
)

from foamflow.commands.monitors import options as opt
from foamflow.openfoam.function_objects import generic_fo as gfo

_MULTILINE = opt.MULTILINE_KINDS


class GenericFoGroup(QGroupBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('genericFoGroup')
        self._key = ''
        self._rows: list[tuple[str, gfo.Key, QWidget, QLabel]] = []   # (variant or '', key, widget, label)
        self._variantBox = QComboBox(self)
        self._variantBox.setObjectName('genericVariant')
        self._itemName = QLineEdit(self)
        self._itemName.setObjectName('genericItemName')
        self._help = QLabel(self)
        self._help.setWordWrap(True)
        self._form = QFormLayout()
        self._head = QFormLayout()          # variant + item name (kept apart: removeRow deletes widgets)
        self._variantLabel = QLabel(self)
        self._itemLabel = QLabel(self)
        self._head.addRow(self._variantLabel, self._variantBox)
        self._head.addRow(self._itemLabel, self._itemName)
        outer = QVBoxLayout(self)
        outer.addLayout(self._head)
        outer.addLayout(self._form)
        outer.addWidget(self._help)
        self._variantBox.currentIndexChanged.connect(self._showVariant)
        self.setVisible(False)

    # -- build -----------------------------------------------------------------------------------------
    def setKey(self, key: str) -> None:
        """Rebuild the rows for typed function object `key` ('' hides the group)."""
        if key == self._key:
            return
        self._key = key
        while self._form.rowCount():
            self._form.removeRow(0)
        self._rows.clear()
        self._variantBox.blockSignals(True)
        self._variantBox.clear()
        self.setVisible(gfo.isGenericKey(key))
        if not gfo.isGenericKey(key):
            self._variantBox.blockSignals(False)
            return
        spec = gfo.GENERIC_SPECS[key]
        self.setTitle(self.tr('Settings') + f' ({spec.type})')
        for k in spec.keys:
            self._addRow('', k)
        for w in (self._variantLabel, self._variantBox, self._itemLabel, self._itemName):
            w.setVisible(bool(spec.variants))
        if spec.variants:
            self._variantLabel.setText(spec.variantLabel)
            self._itemLabel.setText(spec.itemLabel)
            for name in spec.variants:
                self._variantBox.addItem(name, name)
            for variant, keys in spec.variants.items():
                for k in keys:
                    self._addRow(variant, k)
            self._itemName.setText('set1' if spec.type == 'sets' else 'surface1')
        self._variantBox.blockSignals(False)
        self._help.setText(self.tr('Keys read by the v13 source: ') + spec.cite)
        self._showVariant()

    def _addRow(self, variant: str, k: gfo.Key) -> None:
        if k.kind == 'bool':
            widget: QWidget = QCheckBox(self)
            widget.setChecked(bool(k.default))
        elif k.kind == 'choice':
            widget = QComboBox(self)
            for choice in k.choices:
                widget.addItem(choice or self.tr('(default)'), choice)
            widget.setCurrentIndex(max(0, widget.findData(k.default if k.default is not None else '')))
        elif k.kind in _MULTILINE:
            widget = QPlainTextEdit(self)
            widget.setFixedHeight(54)
        else:
            widget = QLineEdit(self)
            if k.default not in (None, ''):
                widget.setPlaceholderText(str(k.default))
        widget.setObjectName(f'generic_{variant + "_" if variant else ""}{k.name}')
        tip = k.help + (f' (v13 default: {k.default})' if k.default not in (None, '') and k.kind != 'bool' else '')
        widget.setToolTip(tip.strip())
        label = QLabel(k.text + (' *' if k.required and k.default is None and k.kind != 'bool' else ''), self)
        self._form.addRow(label, widget)
        self._rows.append((variant, k, widget, label))

    def _showVariant(self) -> None:
        current = self._variantBox.currentData() or ''
        for variant, _k, widget, label in self._rows:
            show = variant in ('', current)
            widget.setVisible(show)
            label.setVisible(show)

    # -- values ----------------------------------------------------------------------------------------
    @staticmethod
    def _get(k: gfo.Key, widget):
        if k.kind == 'bool':
            return widget.isChecked()
        if k.kind == 'choice':
            return widget.currentData() or ''
        if k.kind in _MULTILINE:
            return widget.toPlainText().strip()
        return widget.text().strip()

    @staticmethod
    def _set(k: gfo.Key, widget, value) -> None:
        if k.kind == 'bool':
            widget.setChecked(bool(value))
        elif k.kind == 'choice':
            widget.setCurrentIndex(max(0, widget.findData(value or '')))
        elif k.kind in _MULTILINE:
            widget.setPlainText('' if value is None else str(value))
        else:
            widget.setText('' if value is None else str(value))

    def values(self) -> dict:
        """The settings as shown: {'variant', 'item_name', 'params'} (the rows of the shown variant)."""
        variant = self._variantBox.currentData() or ''
        out = {'params': {k.name: self._get(k, widget) for v, k, widget, _label in self._rows if v in ('', variant)}}
        if gfo.isGenericKey(self._key) and gfo.GENERIC_SPECS[self._key].variants:
            out.update(variant=variant, item_name=self._itemName.text())
        return out

    def read(self) -> dict:
        """Monitor options for the current key (the rule: commands/monitors/options.py)."""
        return opt.read_generic(self._key, self.values())

    def load(self, key: str, options: dict | None) -> None:
        self.setValues(key, opt.generic_values(key, options) if gfo.isGenericKey(key) else {})

    def setValues(self, key: str, values: dict) -> None:
        """Show ``values`` ({'variant', 'item_name', 'params'}) for ``key``."""
        self.setKey(key)
        if not gfo.isGenericKey(key):
            return
        values = {'params': {}, **values}
        if values.get('variant'):
            self._variantBox.setCurrentIndex(max(0, self._variantBox.findData(values['variant'])))
            self._itemName.setText(values.get('item_name') or self._itemName.text())
        for v, k, widget, _label in self._rows:
            if v in ('', values.get('variant', '')) and k.name in values['params']:
                self._set(k, widget, values['params'][k.name])
        self._showVariant()

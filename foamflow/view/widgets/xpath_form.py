#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Declarative QFormLayout rows bound to CoreDB xpaths.

Usage:
    form = XPathForm(xpath_prefix='/numericalConditions/underRelaxationFactors')
    form.addNumber('pressure',       self.tr('Pressure'),       min_=0.0, max_=1.0)
    form.addNumber('pressureFinal',  self.tr('Pressure Final'), min_=0.0, max_=1.0)
    form.addCheck('useMomentumPredictor', self.tr('Use Momentum Predictor'))
    form.addEnum('solver', self.tr('Solver'), ['PCG', 'PBiCGStab', 'GAMG', 'smoothSolver'])
    ...
    form.load(db)            # in dialog _load()
    form.appendTo(writer)    # in dialog save()/_accept()
"""
import logging
from dataclasses import dataclass

from PySide6.QtWidgets import (QWidget, QFormLayout, QLineEdit, QComboBox,
                               QCheckBox, QHBoxLayout)

from foamflow.view.widgets.numeric_validators import apply_numeric_validator_with_feedback


logger = logging.getLogger(__name__)


@dataclass
class _Row:
    xpath: str
    label: str
    widget: QWidget
    getter: object  # callable
    setter: object  # callable


class XPathForm(QWidget):
    """A QWidget containing a QFormLayout whose rows are bound to CoreDB xpaths.

    Each add* method creates a labelled form row and registers a _Row for
    bulk load/save.  Enums are always populated from the CSV enum_values
    column (raw semicolon-joined string) or explicit lists — never hard-coded
    in calling code.
    """

    def __init__(self, xpath_prefix: str = '', parent=None):
        super().__init__(parent)
        self._prefix = xpath_prefix.rstrip('/')
        self._layout = QFormLayout(self)
        self._layout.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.ExpandingFieldsGrow)
        self._rows: list[_Row] = []

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    def _abs(self, xpath: str) -> str:
        """Return an absolute xpath, prepending the prefix if relative."""
        return xpath if xpath.startswith('/') else f'{self._prefix}/{xpath}'

    # ------------------------------------------------------------------
    # Row factory methods
    # ------------------------------------------------------------------

    def addNumber(self, xpath: str, label: str, min_=None, max_=None,
                  kind: str = 'generic', tooltip: str = '') -> QLineEdit:
        """Add a numeric QLineEdit row.

        Args:
            xpath:   Relative or absolute CoreDB xpath.
            label:   Form label text.
            min_:    Optional minimum value (overrides kind default if set).
            max_:    Optional maximum value (overrides kind default if set).
            kind:    Validator quantity kind from numeric_validators.
            tooltip: Extra tooltip text prepended to the unit hint.
        """
        e = QLineEdit(self)
        e.setObjectName('addNumberE')
        apply_numeric_validator_with_feedback(e, kind, label,
                                              xpath=self._abs(xpath))
        if tooltip:
            existing = e.toolTip()
            e.setToolTip(f'{tooltip}\n{existing}' if existing else tooltip)
        self._layout.addRow(label, e)
        self._rows.append(_Row(self._abs(xpath), label, e, e.text, e.setText))
        return e

    def addEnum(self, xpath: str, label: str, items,
                tooltip: str = '') -> QComboBox:
        """Add a QComboBox row.

        ``items`` can be:
        - A list of strings:              ['PCG', 'GAMG', ...]
        - A list of (value, text) tuples: [('pcg', 'PCG'), ...]
        - A raw semicolon-joined string from the inventory CSV: 'PCG;GAMG;...'
        """
        if isinstance(items, str):          # straight from CSV enum_values
            items = [v for v in items.split(';') if v]
        c = QComboBox(self)
        c.setObjectName('addEnumC')
        for it in items:
            value, text = it if isinstance(it, tuple) else (it, it)
            c.addItem(text, value)
        if tooltip:
            c.setToolTip(tooltip)
        self._layout.addRow(label, c)
        self._rows.append(_Row(
            self._abs(xpath), label, c,
            c.currentData,
            lambda v, c=c: c.setCurrentIndex(max(0, c.findData(v))),
        ))
        return c

    def addCheck(self, xpath: str, label: str, xpath_override: str = None,
                 tooltip: str = '') -> QCheckBox:
        """Add a QCheckBox row.  Stored as 'true'/'false' in CoreDB."""
        b = QCheckBox(label, self)
        b.setObjectName('addCheckB')
        if tooltip:
            b.setToolTip(tooltip)
        self._layout.addRow(b)
        ap = self._abs(xpath_override or xpath)
        self._rows.append(_Row(
            ap, label, b,
            lambda b=b: 'true' if b.isChecked() else 'false',
            lambda v, b=b: b.setChecked(str(v).lower() in ('true', 'yes', '1', 'on')),
        ))
        return b

    def addVector(self, xpath: str, label: str, kind: str = 'generic'):
        """Add an x/y/z triple on one row (Fluent style).

        Returns a list of three QLineEdits [x, y, z].
        """
        box = QWidget(self)
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 0, 0, 0)
        edits = []
        for axis in ('x', 'y', 'z'):
            e = QLineEdit(box)
            e.setPlaceholderText(axis.upper())
            apply_numeric_validator_with_feedback(
                e, kind, f'{label} {axis.upper()}',
                xpath=f'{self._abs(xpath)}/{axis}',
            )
            h.addWidget(e)
            edits.append(e)
            self._rows.append(_Row(
                f'{self._abs(xpath)}/{axis}',
                f'{label} {axis.upper()}',
                e, e.text, e.setText,
            ))
        self._layout.addRow(label, box)
        return edits

    # ------------------------------------------------------------------
    # CoreDB binding
    # ------------------------------------------------------------------

    def load(self, db):
        """Read all registered xpaths from *db* (a CoreDB instance)."""
        for r in self._rows:
            try:
                r.setter(db.getValue(r.xpath))
            except LookupError:
                # The intended tolerance: a project saved before this leaf
                # existed simply has no value, and the row keeps its default.
                # CoreDB raises LookupError for exactly that.
                logger.debug('%s: no value at %s; keeping the default',
                             r.label, r.xpath)
            except Exception:
                # Anything else is a real fault -- a bad xpath, a setter that
                # cannot take the stored type. Catching it with the line above
                # made every such bug present as "the field just did not load".
                logger.exception('%s: failed to load %s', r.label, r.xpath)

    def appendTo(self, writer):
        """Write all rows to *writer* (a CoreDBWriter instance)."""
        for r in self._rows:
            writer.append(r.xpath, str(r.getter()), r.label)

    def xpaths(self) -> list[str]:
        """Return all registered absolute xpaths (used by the round-trip tests)."""
        return [r.xpath for r in self._rows]

    def formLayout(self) -> QFormLayout:
        """Expose the underlying QFormLayout for callers that need to insert rows."""
        return self._layout

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The cell selection editor (feature CS, design section 8).

``CellSelectionEditor`` edits one saved whole-cell selection: a matching cell
counts with its full volume.  It is built in code, in five grouped boxes:

1. Name    -- the name, the whole-cell caption and the one-line definition;
2. Scope   -- the region, "Restrict to" (none / cell zone / cell set / box
              tested at the cell centre) and a live "Scope: N cells, V m3";
3. Conditions -- all / any, one row per condition (quantity, component, lower
              bound with a >= / > toggle, upper bound with a <= / < toggle,
              unit, remove), "+ Add condition", a quick-entry box that fills
              a row from text such as ``mag(U) < 0.5`` and, only when a chosen
              field exists as point data alone, the point-data policy row;
4. Preview -- the time, Evaluate and the readout;
5. Use     -- Show in a graphic, Report quantities, Plot over time, Export
              cells (VTU), Export quantities (CSV).

It reads and writes through the ``cell_selections`` sub-API of the Results API
ONLY (design section 6), passed to the constructor.  ``evaluate``, ``report``
and ``export_cells`` are jobs: each is awaited in a task on the running loop
(never on the GUI thread's stack), its button is disabled while it runs and
the job is cancelled when the editor is closed.

Bounds are typed in the display unit the API reports for the field
(``unit``, ``factor``, ``offset``: shown = stored x factor + offset) and stored
in the field file's units; ``Bound.shown`` keeps the typed text and unit.
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import math
import re
from dataclasses import dataclass, replace; from foamflow.view.widgets.layout_items import layoutAt  # noqa: E702
from typing import Optional

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QFileDialog, QFormLayout, QFrame,
                               QGridLayout, QGroupBox, QHBoxLayout, QLabel, QLineEdit,
                               QPushButton, QStackedWidget, QTableWidget, QTableWidgetItem,
                               QToolButton, QVBoxLayout, QWidget)

from foamflow.base.selection import cell_selection as cs
from foamflow.base.selection.cell_selection import (Bound, CellSelectionDefinition, Condition,
                                                    Quantity, Scope)

logger = logging.getLogger(__name__)

PREFIX = 'results.cellSelection.'

CAPTION = 'Whole-cell selection: a matching cell counts with its full volume.'

SCOPE_CHOICES = (('region', 'None (the whole region)'), ('cellZone', 'Cell zone'),
                 ('cellSet', 'Cell set'), ('box', 'Box (cell centre inside)'))
COMBINE_CHOICES = (('all', 'All conditions'), ('any', 'Any condition'))
POINT_DATA_CHOICES = (('refuse', 'Refuse: choose a field stored in cells'),
                      ('average', 'Average point values to cells'))
VECTOR_COMPONENTS = (('magnitude', 'Magnitude'), ('x', 'x'), ('y', 'y'), ('z', 'z'))
LATEST = 'latest'


class CellSelectionFormError(ValueError):
    """The form does not describe a definition yet; the text is what the user sees."""


# --------------------------------------------------------------- API helpers
def _get(obj, key, default=None):
    """``obj[key]`` for a mapping, ``obj.key`` otherwise (API records are either).
    A camelCase key also finds its snake_case spelling (``selectedCount`` finds
    ``selected_count``), which is how the Results API names its fields."""
    if obj is None:
        return default
    snake = re.sub(r'(?<!^)([A-Z])', r'_\1', key).lower()
    if isinstance(obj, dict):
        return obj[key] if key in obj else obj.get(snake, default)
    if hasattr(obj, key):
        return getattr(obj, key)
    return getattr(obj, snake, default)


async def resolve(value):
    """The value of an API answer: a Job (``await job.result()``), an awaitable,
    or a plain value."""
    if inspect.isawaitable(value):
        return await value
    result = getattr(value, 'result', None)
    if callable(result) and hasattr(value, 'cancel'):
        out = result()
        return await out if inspect.isawaitable(out) else out
    return value


def messages(answer) -> list:
    """The problem texts of a validation answer: a list of str / {message} or a
    ValidationReport-like object with ``errors``."""
    if answer is None or answer is True:
        return []
    if isinstance(answer, (list, tuple)):
        items = answer
    else:
        items = _get(answer, 'errors', ()) or ()
        if not items and _get(answer, 'ok', True) is False:
            items = ['The selection was refused.']
    out = []
    for item in items:
        text = _get(item, 'message', None) if not isinstance(item, str) else item
        out.append(str(text if text is not None else item))
    return out


def errorText(exc) -> str:
    """What the user sees for a refused API call (a ValidationError lists its errors)."""
    listed = messages(getattr(exc, 'errors', None) or ())
    return '\n'.join(listed) if listed else str(exc)


def asDefinition(value) -> CellSelectionDefinition:
    """A definition from a record's ``definition``: the object, its JSON text or its dict."""
    if isinstance(value, CellSelectionDefinition):
        return value
    if isinstance(value, dict):
        return cs.fromDict(value)
    return cs.decode(str(value))


def uuidText(selectionId) -> str:
    """The bare uuid of an id given as ``<uuid>`` or ``scaffold:<uuid>``."""
    text = str(selectionId or '')
    return text.split(':', 1)[1] if text.startswith('scaffold:') else text


def findData(combo, value) -> int:
    """``QComboBox.findData`` compares a Python tuple by identity, not by value:
    the quantity keys are tuples, so they are looked up here by equality."""
    for i in range(combo.count()):
        data = combo.itemData(i)
        if data == value or (isinstance(data, (list, tuple)) and isinstance(value, (list, tuple))
                             and tuple(data) == tuple(value)):
            return i
    return -1


def numText(value) -> str:
    """The shortest text that reads back as exactly ``value`` ('1' for 1.0)."""
    text = repr(float(value))
    return text[:-2] if text.endswith('.0') else text


def volumeText(value) -> str:
    return f'{float(value):.6g}'


def _plural(n, word='cell') -> str:
    return f'{n} {word}' if n == 1 else f'{n} {word}s'


def readout(evaluation) -> str:
    """The Preview readout of an evaluation answer (status ok / empty / unavailable).
    Unavailable shows the reason and no number."""
    status = str(_get(evaluation, 'status', '') or '')
    if status == 'unavailable' or status not in ('ok', 'empty'):
        reason = _get(evaluation, 'reason', '') or 'no reason was given'
        return f'Not available: {reason}'
    n = int(_get(evaluation, 'selectedCount', 0) or 0)
    m = int(_get(evaluation, 'scopedCount', 0) or 0)
    v = float(_get(evaluation, 'selectedVolume', 0.0) or 0.0)
    vs = float(_get(evaluation, 'scopedVolume', 0.0) or 0.0)
    fraction = _get(evaluation, 'fraction', None)
    share = (f'({float(fraction) * 100:.1f} %)' if fraction is not None
             else '(no fraction: the scope has no volume)')
    body = f'{_plural(n)} selected of {m} · {volumeText(v)} m3 of {volumeText(vs)} m3 {share}'
    if status == 'empty':
        return f'No cell matches. {body}'
    return body


# --------------------------------------------------------------- quick entry
_NUM = r'[-+]?(?:\d+\.?\d*|\.\d+)(?:[eE][-+]?\d+)?'
_OPS = {'<': ('upper', False), '<=': ('upper', True), '≤': ('upper', True),
        '>': ('lower', False), '>=': ('lower', True), '≥': ('lower', True)}
_OP = r'(<=|>=|≤|≥|<|>)'
_VOLUME_NAMES = ('v', 'volume', 'cellvolume', 'cell volume')


@dataclass(frozen=True)
class QuickEntry:
    kind: str                       # 'field' | 'cellVolume'
    name: str = ''
    component: str = ''
    lower: Optional[tuple] = None   # (text, inclusive)
    upper: Optional[tuple] = None


def _quantityOf(text: str):
    t = text.strip()
    m = re.fullmatch(r'mag\(\s*([A-Za-z_][\w.:]*)\s*\)', t) or re.fullmatch(r'\|\s*([A-Za-z_][\w.:]*)\s*\|', t)
    if m:
        return 'field', m.group(1), 'magnitude'
    m = re.fullmatch(r'([A-Za-z_][\w:]*)\s*\[\s*([0-2])\s*\]', t)
    if m:
        return 'field', m.group(1), 'xyz'[int(m.group(2))]
    m = re.fullmatch(r'([A-Za-z_][\w:]*)\.([xyz])', t)
    if m:
        return 'field', m.group(1), m.group(2)
    if t.lower() in _VOLUME_NAMES:
        return 'cellVolume', '', ''
    m = re.fullmatch(r'[A-Za-z_][\w.:]*', t)
    if m:
        return 'field', t, ''
    raise ValueError(f'"{text.strip()}" is not a field, mag(F), F[0..2], F.x or V.')


def parseQuickEntry(text: str) -> QuickEntry:
    """``mag(U) < 0.5``, ``U[1] > 0.3``, ``T >= 330``, ``V < 0.01`` or a range
    ``0.1 <= |U| < 0.5``; ValueError with the text to show otherwise."""
    t = str(text or '').strip()
    m = re.fullmatch(rf'({_NUM})\s*{_OP}\s*(.+?)\s*{_OP}\s*({_NUM})', t)
    if m:
        a, op1, q, op2, b = m.groups()
        side1, side2 = _OPS[op1][0], _OPS[op2][0]
        if side1 != side2:
            raise ValueError('A range reads low < quantity < high (or high > quantity > low).')
        kind, name, comp = _quantityOf(q)
        if side1 == 'upper':        # a < Q < b
            return QuickEntry(kind, name, comp, (a, _OPS[op1][1]), (b, _OPS[op2][1]))
        return QuickEntry(kind, name, comp, (b, _OPS[op2][1]), (a, _OPS[op1][1]))   # a > Q > b
    m = re.fullmatch(rf'(.+?)\s*{_OP}\s*({_NUM})', t)
    if m:
        q, op, value = m.groups()
        kind, name, comp = _quantityOf(q)
        side, inclusive = _OPS[op]
        bound = (value, inclusive)
        return QuickEntry(kind, name, comp, bound if side == 'lower' else None,
                          bound if side == 'upper' else None)
    raise ValueError('Type a condition such as mag(U) < 0.5, T > 330 or 0.1 <= |U| < 0.5.')


# --------------------------------------------------------------- sources
@dataclass(frozen=True)
class Source:
    """One quantity the user can pick, as condition_sources reports it."""
    kind: str                 # 'field' | 'cellVolume' | 'expression'
    name: str = ''            # field name or expression id
    label: str = ''
    valueKind: str = ''       # 'scalar' | 'vector' | '' (unknown)
    unit: str = ''            # display unit
    factor: float = 1.0       # shown = stored x factor + offset
    offset: float = 0.0
    location: str = 'cell'    # 'cell' | 'point' | 'both'

    def toFile(self, shown: float) -> float:
        factor = self.factor if self.factor else 1.0
        return (shown - self.offset) / factor if (factor != 1.0 or self.offset) else shown

    def toShown(self, stored: float) -> float:
        return stored * self.factor + self.offset if (self.factor != 1.0 or self.offset) else stored


CELL_VOLUME = Source('cellVolume', '', 'Cell volume', 'scalar', 'm3')


def _number(value, default):
    try:
        out = float(value)
    except (TypeError, ValueError):
        return default
    return out if math.isfinite(out) else default


def _conditionSource(entry) -> Optional[Source]:
    """One ConditionSource(kind, name, label, components, file_unit, display_unit,
    display_factor, expression_id, point_only, written, note) as a Source."""
    kind = str(_get(entry, 'kind', '') or '')
    if kind == 'cellVolume':
        return CELL_VOLUME
    components = tuple(_get(entry, 'components', ('',)) or ('',))
    valueKind = 'vector' if len(components) > 1 else 'scalar'
    unit = str(_get(entry, 'display_unit', '') or _get(entry, 'file_unit', '') or '')
    factor = _number(_get(entry, 'display_factor', 1.0), 1.0) or 1.0
    location = 'point' if _get(entry, 'point_only', False) else 'cell'
    if kind == 'field':
        name = str(_get(entry, 'name', '') or '')
        return Source('field', name, str(_get(entry, 'label', '') or name), valueKind, unit, factor,
                      0.0, location) if name else None
    if kind == 'expression':
        eid = str(_get(entry, 'expression_id', '') or '')
        label = str(_get(entry, 'label', '') or eid)
        return Source('expression', eid, f'Expression {label}', valueKind, unit, factor,
                      0.0, location) if eid else None
    return None


def sourcesOf(answer) -> list:
    """The pickable quantities of a condition_sources answer: the Results API's
    tuple of ConditionSource, or a mapping with ``fields`` and ``expressions``."""
    if isinstance(answer, (list, tuple)):
        return [s for s in (_conditionSource(e) for e in answer) if s is not None]
    out = []
    for entry in _get(answer, 'fields', ()) or ():
        if isinstance(entry, str):
            out.append(Source('field', entry, entry))
            continue
        name = str(_get(entry, 'name', '') or '')
        if not name:
            continue
        out.append(Source('field', name, name, str(_get(entry, 'kind', '') or ''),
                          str(_get(entry, 'unit', '') or ''), _number(_get(entry, 'factor', 1.0), 1.0),
                          _number(_get(entry, 'offset', 0.0), 0.0),
                          str(_get(entry, 'location', 'cell') or 'cell')))
    out.append(CELL_VOLUME)
    for entry in _get(answer, 'expressions', ()) or ():
        if isinstance(entry, str):
            out.append(Source('expression', entry, f'Expression {entry}', 'scalar'))
            continue
        eid = str(_get(entry, 'id', '') or '')
        if not eid:
            continue
        name = str(_get(entry, 'name', '') or eid)
        out.append(Source('expression', eid, f'Expression {name}', str(_get(entry, 'kind', 'scalar') or ''),
                          str(_get(entry, 'unit', '') or ''), _number(_get(entry, 'factor', 1.0), 1.0),
                          _number(_get(entry, 'offset', 0.0), 0.0),
                          str(_get(entry, 'location', 'cell') or 'cell')))
    return out


# --------------------------------------------------------------- report data
def reportRows(report) -> list:
    """The per-time rows of a report answer (``rows`` attribute / key, or the sequence itself)."""
    if report is None:
        return []
    rows = _get(report, 'rows', None)
    if rows is None and isinstance(report, (list, tuple)):
        rows = report
    specs = _get(report, 'fields', None) if not isinstance(report, (list, tuple)) else None
    return [_flatRow(row, specs) for row in (rows or ())]


def _flatRow(row, specs):
    """A Results API ReportRow (``values`` in the order of the report's
    ReportField ``fields``, time label plus ``time_value``) as the row shape the
    table reads: ``time`` a number, ``fields`` {label: {mean, integral, unit}}."""
    values = _get(row, 'values', None)
    if values is None or not specs:
        return row
    fields = {}
    for spec, value in zip(specs, values):
        factor = _number(_get(spec, 'display_factor', 1.0), 1.0) or 1.0   # shown = stored x factor
        unit = str(_get(spec, 'unit', '') or '')
        if factor != 1.0:                              # the bounds are typed in this unit: so is the report
            unit = str(_get(spec, 'display_unit', '') or '') or unit
        mean, integral = _get(value, 'mean', None), _get(value, 'integral', None)
        fields[str(_get(spec, 'label', '') or _get(spec, 'field', ''))] = {
            'mean': None if mean is None else mean * factor,
            'integral': None if integral is None else integral * factor,
            'unit': unit, 'reason': _get(value, 'reason', '')}
    time = _get(row, 'timeValue', None)
    keys = ('status', 'reason', 'selectedCount', 'scopedCount', 'selectedVolume', 'scopedVolume', 'fraction')
    out = {k: _get(row, k, None) for k in keys}
    out.update(time=time if time is not None else _get(row, 'time', None), fields=fields,
               notes=tuple(_get(row, 'notes', ()) or ()))
    return out


def _fieldEntry(row, field):
    fields = _get(row, 'fields', None) or {}
    return _get(fields, field, None)


def rowValue(row, key, field=None):
    """One quantity of a report row; None when unavailable (never 0 for unavailable)."""
    if str(_get(row, 'status', 'ok')) == 'unavailable':
        return None
    if field is not None:
        value = _get(_fieldEntry(row, field), key, None)
    else:
        value = _get(row, key, None)
        if key == 'fraction' and value is not None:
            value = float(value) * 100.0
    return None if value is None else float(value)


def seriesOf(rows, key, field=None):
    """(times, values) for the chart: an unavailable value is NaN, so the line breaks there."""
    xs, ys = [], []
    for row in rows:
        try:
            x = float(_get(row, 'time', 0.0))
        except (TypeError, ValueError):
            continue
        value = rowValue(row, key, field)
        xs.append(x)
        ys.append(float('nan') if value is None else value)
    return xs, ys


def reportFields(rows) -> list:
    names = []
    for row in rows:
        for name in (_get(row, 'fields', None) or {}):
            if name not in names:
                names.append(name)
    return names


# --------------------------------------------------------------- one condition row
class ConditionRow(QFrame):
    """quantity · component · [>= | >] lower · [<= | <] upper · unit · remove."""

    changed = Signal()
    removeRequested = Signal(object)

    def __init__(self, editor: 'CellSelectionEditor', parent=None):
        super().__init__(parent)
        self._editor = editor
        self._loaded = {'lower': None, 'upper': None}   # side -> (text, Bound) as loaded
        self.setObjectName(PREFIX + 'condition')
        self.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QHBoxLayout(self)
        layout.setContentsMargins(4, 2, 4, 2)
        self.quantity = QComboBox()
        self.quantity.setObjectName(PREFIX + 'condition.quantity')
        self.quantity.setToolTip(self.tr('The quantity compared in every cell'))
        self.component = QComboBox()
        self.component.setObjectName(PREFIX + 'condition.component')
        self.lowerOp = self._opButton('lowerOp', '≥', '>')
        self.lower = QLineEdit()
        self.lower.setObjectName(PREFIX + 'condition.lower')
        self.lower.setPlaceholderText(self.tr('no lower bound'))
        self.upperOp = self._opButton('upperOp', '≤', '<')
        self.upper = QLineEdit()
        self.upper.setObjectName(PREFIX + 'condition.upper')
        self.upper.setPlaceholderText(self.tr('no upper bound'))
        self.unit = QLabel()
        self.unit.setObjectName(PREFIX + 'condition.unit')
        self.remove = QToolButton()
        self.remove.setObjectName(PREFIX + 'condition.remove')
        self.remove.setText('✕')
        self.remove.setToolTip(self.tr('Remove this condition'))
        self.remove.setAutoRaise(True)
        layout.addWidget(self.quantity, 2)
        layout.addWidget(self.component, 1)
        layout.addWidget(self.lowerOp)
        layout.addWidget(self.lower, 1)
        layout.addWidget(self.upperOp)
        layout.addWidget(self.upper, 1)
        layout.addWidget(self.unit)
        layout.addWidget(self.remove)
        self.fillQuantities()
        self.quantity.currentIndexChanged.connect(self._quantityChanged)
        self.component.currentIndexChanged.connect(lambda *_: self.changed.emit())
        self.lower.textChanged.connect(lambda *_: self.changed.emit())
        self.upper.textChanged.connect(lambda *_: self.changed.emit())
        self.remove.clicked.connect(lambda: self.removeRequested.emit(self))
        self._quantityChanged()

    def _opButton(self, key, inclusive, exclusive):
        button = QToolButton()
        button.setObjectName(PREFIX + 'condition.' + key)
        button.setCheckable(True)          # checked = exclusive
        button.setText(inclusive)
        button.setToolTip(self.tr('Click to switch between {0} (a value on the bound matches) '
                                  'and {1} (it does not)').format(inclusive, exclusive))
        button.toggled.connect(lambda on: (button.setText(exclusive if on else inclusive),
                                           self.changed.emit()))
        return button

    # ------------------------------------------------------------ quantities
    def fillQuantities(self):
        current = self.quantity.currentData()
        self.quantity.blockSignals(True)
        self.quantity.clear()
        for source in self._editor.sources():
            self.quantity.addItem(source.label, (source.kind, source.name))
        if current is not None:
            self._select(current)
        self.quantity.blockSignals(False)

    def _select(self, key) -> None:
        index = findData(self.quantity, key)
        if index < 0:                       # kept even when the case does not list it now
            kind, name = key
            label = name if kind == 'field' else ('Cell volume' if kind == 'cellVolume'
                                                  else f'Expression {name}')
            self.quantity.addItem(label, key)
            index = self.quantity.count() - 1
        self.quantity.setCurrentIndex(index)

    def source(self) -> Optional[Source]:
        key = self.quantity.currentData()
        if key is None:
            return None
        return self._editor.sourceFor(*key)

    def quantityKey(self):
        return self.quantity.currentData()

    def _quantityChanged(self, *_):
        self._loaded = {'lower': None, 'upper': None}
        key = self.quantity.currentData()
        source = self.source()
        self.component.blockSignals(True)
        current = self.component.currentData()
        self.component.clear()
        if key is None or key[0] == 'cellVolume':
            choices = ()
        elif source is not None and source.valueKind == 'vector':
            choices = VECTOR_COMPONENTS
        elif source is not None:
            choices = ()
        else:                               # not listed by the case: any component may apply
            choices = (('', '(none)'),) + VECTOR_COMPONENTS
        for value, label in choices:
            self.component.addItem(self.tr(label), value)
        if choices:
            index = self.component.findData(current)
            self.component.setCurrentIndex(index if index >= 0 else 0)
        self.component.setVisible(bool(choices))
        self.component.blockSignals(False)
        self.unit.setText(source.unit if source is not None else '')
        self.changed.emit()

    def componentValue(self) -> str:
        if not self.component.count():
            return ''
        return str(self.component.currentData() or '')

    # ------------------------------------------------------------ bounds
    def lowerInclusive(self) -> bool:
        return not self.lowerOp.isChecked()

    def upperInclusive(self) -> bool:
        return not self.upperOp.isChecked()

    def setLowerInclusive(self, on: bool):
        self.lowerOp.setChecked(not on)

    def setUpperInclusive(self, on: bool):
        self.upperOp.setChecked(not on)

    def _bound(self, side, edit, inclusive, where) -> Optional[Bound]:
        text = edit.text().strip()
        if not text:
            return None
        loaded = self._loaded.get(side)
        if loaded is not None and loaded[0] == text:
            return replace(loaded[1], inclusive=inclusive)
        try:
            shown = float(text)
        except ValueError:
            raise CellSelectionFormError(f'{where}: the {side} bound "{text}" is not a number.') from None
        if not math.isfinite(shown):
            raise CellSelectionFormError(f'{where}: the {side} bound must be a finite number.')
        source = self.source()
        unit = source.unit if source is not None else ''
        value = source.toFile(shown) if source is not None else shown
        return Bound(value=value, inclusive=inclusive, shown=f'{text} {unit}'.strip())

    def condition(self, index: int = 1) -> Condition:
        where = f'Condition {index}'
        key = self.quantity.currentData()
        if key is None:
            raise CellSelectionFormError(f'{where}: choose a quantity.')
        kind, name = key
        quantity = Quantity(kind=kind, field=name if kind == 'field' else '',
                            component=self.componentValue(),
                            expressionId=name if kind == 'expression' else '')
        lower = self._bound('lower', self.lower, self.lowerInclusive(), where)
        upper = self._bound('upper', self.upper, self.upperInclusive(), where)
        if lower is None and upper is None:
            raise CellSelectionFormError(f'{where}: give a lower or an upper bound.')
        return Condition(quantity=quantity, lower=lower, upper=upper)

    def _textFor(self, bound: Bound, source: Optional[Source]) -> str:
        shown = (bound.shown or '').strip()
        unit = source.unit if source is not None else ''
        if shown:
            number = shown[:-len(unit)].strip() if unit and shown.endswith(unit) else shown
            try:
                float(number)
                return number
            except ValueError:
                pass
        stored = float(bound.value)
        return numText(source.toShown(stored) if source is not None else stored)

    def setCondition(self, condition: Condition):
        q = condition.quantity
        name = q.field if q.kind == 'field' else (q.expressionId if q.kind == 'expression' else '')
        self._select((q.kind, name))
        index = self.component.findData(q.component)
        if q.component and index < 0:
            self.component.addItem(q.component, q.component)
            index = self.component.count() - 1
            self.component.setVisible(True)
        if index >= 0:
            self.component.setCurrentIndex(index)
        source = self.source()
        for side, edit, setInclusive, bound in (('lower', self.lower, self.setLowerInclusive, condition.lower),
                                                ('upper', self.upper, self.setUpperInclusive, condition.upper)):
            if bound is None:
                edit.setText('')
                setInclusive(True)
                self._loaded[side] = None
                continue
            text = self._textFor(bound, source)
            edit.setText(text)
            setInclusive(bool(bound.inclusive))
            self._loaded[side] = (text, bound)

    def fill(self, entry: QuickEntry):
        self._select((entry.kind, entry.name))
        if entry.component:
            index = self.component.findData(entry.component)
            if index >= 0:
                self.component.setCurrentIndex(index)
        for edit, setInclusive, bound in ((self.lower, self.setLowerInclusive, entry.lower),
                                          (self.upper, self.setUpperInclusive, entry.upper)):
            edit.setText(bound[0] if bound else '')
            setInclusive(bound[1] if bound else True)


# --------------------------------------------------------------- the editor
class CellSelectionEditor(QWidget):
    """Edits one saved cell selection through the ``cell_selections`` API."""

    saved = Signal(object)          # the stored record
    cancelled = Signal()
    failed = Signal(str)
    showRequested = Signal(str)     # the selection id: draw it in a graphic

    def __init__(self, api=None, parent=None):
        super().__init__(parent)
        self.setObjectName(PREFIX + 'root')
        self._api = api
        self._record = None
        self._id: Optional[str] = None
        self._answer = None                     # last condition_sources answer
        self._sources: list = [CELL_VOLUME]
        self._regions: list = ['']
        self._rows: list = []
        self._pointData = 'refuse'
        self._loading = False
        self._jobs: dict = {}                   # action -> running API job
        self._tasks: set = set()
        self._lastReport = None
        self._lastEvaluation = None
        self._shownCount = 0                    # FA-A57-8: bumped when another selection is shown
        self._scopeCount = 0                    # FA-A57-8: the newest scope request
        self._chart = None
        self._loading = True                    # no API call while the boxes are built

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._buildName())
        outer.addWidget(self._buildScope())
        outer.addWidget(self._buildConditions())
        outer.addWidget(self._buildPreview())
        outer.addWidget(self._buildUse())

        self._error = QLabel()
        self._error.setObjectName(PREFIX + 'error')
        self._error.setWordWrap(True)
        self._error.setVisible(False)
        self._style(self._error, 'danger')
        outer.addWidget(self._error)
        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self._saveButton = QPushButton(self.tr('Save'))
        self._saveButton.setObjectName(PREFIX + 'save')
        self._cancelButton = QPushButton(self.tr('Cancel'))
        self._cancelButton.setObjectName(PREFIX + 'cancel')
        buttons.addWidget(self._saveButton)
        buttons.addWidget(self._cancelButton)
        outer.addLayout(buttons)
        outer.addStretch(1)

        self._scopeTimer = QTimer(self)
        self._scopeTimer.setSingleShot(True)
        self._scopeTimer.setInterval(400)
        self._scopeTimer.timeout.connect(lambda: self._run(self.refreshScopeAsync(), 'scope'))

        self._saveButton.clicked.connect(lambda: self._run(self.saveAsync(), 'save'))
        self._cancelButton.clicked.connect(self.cancel)
        self._loading = False
        self._refreshUse()
        if api is None:
            self._setError(self.tr('The cell selection service is not available for this case.'))

    # ------------------------------------------------------------ boxes
    @staticmethod
    def _style(widget, tone):
        try:
            from foamflow.view.theming import status_colors as sc
            from .themed_style import bindStyle
            colour = {'danger': sc.danger, 'muted': sc.muted, 'success': sc.success}[tone]
            bindStyle(widget, lambda: f'color: {colour()};')
        except Exception:
            logger.debug('cell selection editor: no theme colours', exc_info=True)

    def _box(self, key, title):
        box = QGroupBox(self.tr(title))
        box.setObjectName(PREFIX + key)
        return box

    def _buildName(self):
        box = self._box('nameBox', 'Name')
        layout = QVBoxLayout(box)
        self._name = QLineEdit()
        self._name.setObjectName(PREFIX + 'name')
        self._name.setToolTip(self.tr('Name: starts with a letter or _; letters, digits, _ - only; '
                                      'must be unique'))
        self._caption = QLabel(self.tr(CAPTION))
        self._caption.setObjectName(PREFIX + 'caption')
        self._caption.setWordWrap(True)
        self._style(self._caption, 'muted')
        self._describe = QLabel()
        self._describe.setObjectName(PREFIX + 'definition')
        self._describe.setWordWrap(True)
        self._describe.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(self._name)
        layout.addWidget(self._caption)
        layout.addWidget(self._describe)
        return box

    def _buildScope(self):
        box = self._box('scopeBox', 'Scope')
        form = QFormLayout(box)
        self._region = QComboBox()
        self._region.setObjectName(PREFIX + 'region')
        self._restrict = QComboBox()
        self._restrict.setObjectName(PREFIX + 'restrict')
        for value, label in SCOPE_CHOICES:
            self._restrict.addItem(self.tr(label), value)
        self._scopeStack = QStackedWidget()
        self._scopeStack.setObjectName(PREFIX + 'scopeDetail')
        self._scopeStack.addWidget(QWidget())
        self._zone = QComboBox()
        self._zone.setObjectName(PREFIX + 'zone')
        self._zone.setEditable(True)
        self._scopeStack.addWidget(self._zone)
        self._cellSet = QComboBox()
        self._cellSet.setObjectName(PREFIX + 'cellSet')
        self._cellSet.setEditable(True)
        self._scopeStack.addWidget(self._cellSet)
        boxHost = QWidget()
        grid = QGridLayout(boxHost)
        grid.setContentsMargins(0, 0, 0, 0)
        self._boxEdits = {}
        for col, axis in enumerate('xyz', start=1):
            grid.addWidget(QLabel(axis), 0, col, Qt.AlignmentFlag.AlignHCenter)
        for r, corner in enumerate(('min', 'max'), start=1):
            grid.addWidget(QLabel(self.tr(corner.capitalize())), r, 0)
            for col, axis in enumerate('xyz', start=1):
                edit = QLineEdit()
                edit.setObjectName(PREFIX + f'box.{corner}.{axis}')
                grid.addWidget(edit, r, col)
                self._boxEdits[(corner, axis)] = edit
                edit.textChanged.connect(self._scopeChanged)
        boxNote = QLabel(self.tr('A cell is inside when its cell centre is inside the box '
                                 '(the faces count as inside).'))
        boxNote.setWordWrap(True)
        self._style(boxNote, 'muted')
        grid.addWidget(boxNote, 3, 0, 1, 4)
        self._scopeStack.addWidget(boxHost)
        self._scopeLine = QLabel(self.tr('Scope: not counted yet'))
        self._scopeLine.setObjectName(PREFIX + 'scopeLine')
        form.addRow(self.tr('Region'), self._region)
        form.addRow(self.tr('Restrict to'), self._restrict)
        form.addRow('', self._scopeStack)
        form.addRow('', self._scopeLine)
        self._region.currentIndexChanged.connect(self._regionChanged)
        self._restrict.currentIndexChanged.connect(self._restrictChanged)
        self._zone.currentTextChanged.connect(self._scopeChanged)
        self._cellSet.currentTextChanged.connect(self._scopeChanged)
        self._restrictChanged()
        return box

    def _buildConditions(self):
        box = self._box('conditionsBox', 'Conditions')
        layout = QVBoxLayout(box)
        head, quick, actions = QHBoxLayout(), QHBoxLayout(), QHBoxLayout()
        # The rows from top to bottom: Match, Quick entry, + Add condition.
        # Each joins while empty, then fills (layout_items.py).
        for row in (head, quick, actions):
            layout.addLayout(row)
            row.setSpacing(0)   # the spacing the editor has shown since GW.6
        head.addWidget(QLabel(self.tr('Match')))
        self._combine = QComboBox()
        self._combine.setObjectName(PREFIX + 'combine')
        for value, label in COMBINE_CHOICES:
            self._combine.addItem(self.tr(label), value)
        head.addWidget(self._combine, 1)
        self._rowsHost = QWidget()
        self._rowsLayout = QVBoxLayout(self._rowsHost)
        self._rowsLayout.setContentsMargins(0, 0, 0, 0)
        self._noConditions = QLabel(self.tr('No condition: every cell of the scope is selected.'))
        self._noConditions.setObjectName(PREFIX + 'noConditions')
        self._style(self._noConditions, 'muted')
        self._rowsLayout.addWidget(self._noConditions)
        layout.addWidget(self._rowsHost)
        self._addButton = QPushButton(self.tr('+ Add condition'))
        self._addButton.setObjectName(PREFIX + 'addCondition')
        actions.addWidget(self._addButton)
        actions.addStretch(1)
        quick.addWidget(QLabel(self.tr('Quick entry')))
        self._quick = QLineEdit()
        self._quick.setObjectName(PREFIX + 'quick')
        self._quick.setPlaceholderText(self.tr('e.g. mag(U) < 0.5, T > 330 or 0.1 <= |U| < 0.5'))
        self._quickButton = QPushButton(self.tr('Add'))
        self._quickButton.setObjectName(PREFIX + 'quick.add')
        quick.addWidget(self._quick, 1)
        quick.addWidget(self._quickButton)
        self._pointRow = QWidget()
        self._pointRow.setObjectName(PREFIX + 'pointDataRow')
        point = QHBoxLayout(self._pointRow)
        point.setContentsMargins(0, 0, 0, 0)
        self._pointNote = QLabel()
        self._pointNote.setWordWrap(True)
        self._pointPolicy = QComboBox()
        self._pointPolicy.setObjectName(PREFIX + 'pointData')
        for value, label in POINT_DATA_CHOICES:
            self._pointPolicy.addItem(self.tr(label), value)
        point.addWidget(self._pointNote, 1)
        point.addWidget(self._pointPolicy)
        self._pointRow.setVisible(False)
        layout.addWidget(self._pointRow)
        self._addButton.clicked.connect(lambda: self.addCondition())
        self._quickButton.clicked.connect(self._quickTyped)
        self._quick.returnPressed.connect(self._quickTyped)
        self._combine.currentIndexChanged.connect(self._definitionChanged)
        self._pointPolicy.currentIndexChanged.connect(self._pointPolicyChanged)
        return box

    def _buildPreview(self):
        box = self._box('previewBox', 'Preview')
        layout = QVBoxLayout(box)
        row = QHBoxLayout()
        row.addWidget(QLabel(self.tr('Time')))
        self._time = QComboBox()
        self._time.setObjectName(PREFIX + 'time')
        self._time.addItem(self.tr('Latest'), LATEST)
        self._evaluateButton = QPushButton(self.tr('Evaluate'))
        self._evaluateButton.setObjectName(PREFIX + 'evaluate')
        row.addWidget(self._time, 1)
        row.addWidget(self._evaluateButton)
        layout.addLayout(row)
        self._readout = QLabel(self.tr('Press Evaluate to count the selected cells.'))
        self._readout.setObjectName(PREFIX + 'readout')
        self._readout.setWordWrap(True)
        self._notes = QLabel()
        self._notes.setObjectName(PREFIX + 'notes')
        self._notes.setWordWrap(True)
        self._style(self._notes, 'muted')
        layout.addWidget(self._readout)
        layout.addWidget(self._notes)
        self._evaluateButton.clicked.connect(lambda: self._run(self.evaluateAsync(), 'evaluate'))
        return box

    def _buildUse(self):
        box = self._box('useBox', 'Use')
        layout = QVBoxLayout(box)
        grid = QGridLayout(); layout.addLayout(grid)
        self._useButtons = {}
        for i, (key, label) in enumerate((('show', 'Show in a graphic'), ('report', 'Report quantities'),
                                          ('plot', 'Plot over time'), ('exportCells', 'Export cells (VTU)…'),
                                          ('exportQuantities', 'Export quantities (CSV)…'))):
            button = QPushButton(self.tr(label))
            button.setObjectName(PREFIX + 'use.' + key)
            grid.addWidget(button, i // 2, i % 2)
            self._useButtons[key] = button
        # 'grid' joined the layout above, while still empty (layout_items.py)
        self._exportAll = QCheckBox(self.tr('Every time (one file per time; the CSV lists every time)'))
        self._exportAll.setObjectName(PREFIX + 'use.allTimes')
        layout.addWidget(self._exportAll)
        self._useStatus = QLabel()
        self._useStatus.setObjectName(PREFIX + 'use.status')
        self._useStatus.setWordWrap(True)
        layout.addWidget(self._useStatus)
        self._table = QTableWidget()
        self._table.setObjectName(PREFIX + 'use.table')
        self._table.setVisible(False)
        self._table.verticalHeader().setVisible(False)
        layout.addWidget(self._table)
        self._chartRow = QWidget()
        chartLayout = QHBoxLayout(self._chartRow)
        chartLayout.setContentsMargins(0, 0, 0, 0)
        chartLayout.addWidget(QLabel(self.tr('Plot')))
        self._chartQuantity = QComboBox()
        self._chartQuantity.setObjectName(PREFIX + 'use.plotQuantity')
        chartLayout.addWidget(self._chartQuantity, 1)
        self._chartRow.setVisible(False)
        layout.addWidget(self._chartRow)
        self._chartHost = QVBoxLayout()
        layout.addLayout(self._chartHost)
        b = self._useButtons
        b['show'].clicked.connect(self.showInGraphic)
        b['report'].clicked.connect(lambda: self._run(self.reportAsync(), 'report'))
        b['plot'].clicked.connect(lambda: self._run(self.plotAsync(), 'plot'))
        b['exportCells'].clicked.connect(lambda: self._run(self.exportCellsAsync(), 'exportCells'))
        b['exportQuantities'].clicked.connect(
            lambda: self._run(self.exportQuantitiesAsync(), 'exportQuantities'))
        self._chartQuantity.currentIndexChanged.connect(lambda *_: self._drawChart())
        return box

    # ------------------------------------------------------------ accessors
    def api(self):
        return self._api

    def record(self):
        return self._record

    def selectionId(self) -> Optional[str]:
        return self._id

    def isNew(self) -> bool:
        return self._id is None

    def name(self) -> str:
        return self._name.text().strip()

    def setName(self, text: str):
        self._name.setText(text)

    def sources(self) -> list:
        return list(self._sources)

    def sourceFor(self, kind, name) -> Optional[Source]:
        for source in self._sources:
            if source.kind == kind and source.name == name:
                return source
        return None

    def conditionRows(self) -> list:
        return list(self._rows)

    def readoutText(self) -> str:
        return self._readout.text()

    def scopeText(self) -> str:
        return self._scopeLine.text()

    def errorText(self) -> str:
        return self._error.text()

    def useStatusText(self) -> str:
        return self._useStatus.text()

    def pointDataRowShown(self) -> bool:
        return not self._pointRow.isHidden()

    def lastReport(self):
        return self._lastReport

    # ------------------------------------------------------------ sources
    def previewTime(self):
        data = self._time.currentData()
        return data if data is not None else (self._time.currentText() or LATEST)

    def loadSources(self, region: str = ''):
        """Ask the API what the region offers (regions, zones, sets, fields,
        expressions, times) and refill the combos, keeping the user's choices."""
        answer = None
        if self._api is not None:
            try:
                answer = self._api.condition_sources(region=region, time=self.previewTime())
            except Exception as exc:
                logger.info('cell selection editor: condition sources refused: %s', exc)
                self._setError(errorText(exc))
        self._answer = answer
        self._sources = sourcesOf(answer)
        if isinstance(answer, (list, tuple)):      # the Results API lists quantities only
            answer = self._caseLists(region)
        self._loading, was = True, self._loading
        try:
            regions = [str(r) for r in (_get(answer, 'regions', None) or [])] or [region or '']
            self._regions = regions
            current = region if region in regions else regions[0]
            self._region.blockSignals(True)
            self._region.clear()
            for r in regions:
                self._region.addItem(r if r else self.tr('(single region)'), r)
            self._region.setCurrentIndex(max(0, self._region.findData(current)))
            self._region.blockSignals(False)
            self._refill(self._zone, _get(answer, 'zones', None) or ())
            self._refill(self._cellSet, _get(answer, 'cellSets', None) or ())
            times = [str(t) for t in (_get(answer, 'times', None) or ())]
            chosen = self.previewTime()
            self._time.blockSignals(True)
            self._time.clear()
            self._time.addItem(self.tr('Latest'), LATEST)
            for t in times:
                self._time.addItem(t, t)
            self._time.setCurrentIndex(max(0, self._time.findData(chosen)))
            self._time.blockSignals(False)
            for row in self._rows:
                row.fillQuantities()
                row._quantityChanged()
        finally:
            self._loading = was
        self._refreshPointRow()

    def _caseLists(self, region: str) -> dict:
        """Regions, cell zones and times from the Results API's case context
        (``api.api.context``: regions(), cell_zones(region), times()); a list
        the context cannot give stays empty and its combo stays editable."""
        context = getattr(getattr(self._api, 'api', None), 'context', None)
        out = {'regions': [], 'zones': [], 'cellSets': [], 'times': []}
        if context is None:
            return out
        for key, call in (('regions', lambda: context.regions()),
                          ('zones', lambda: context.cell_zones(region)),
                          ('times', lambda: context.times())):
            try:
                out[key] = [str(_get(x, 'name', x)) for x in call()]
                if key == 'zones':      # 'All' is the store's whole-region entry, not a cell zone
                    out[key] = [z for z in out[key] if z and z != 'All']
            except Exception as exc:    # noqa: BLE001 - a list the case cannot give stays empty
                logger.info('cell selection editor: no %s from the case: %s', key, exc)
        try:    # the readable cell sets of the region, from the case folder
            from foamflow.services.results.results_service import ResultsService
            out['cellSets'] = ResultsService.instance().cell_set_names(region or '')
        except Exception as exc:    # noqa: BLE001 - the combo stays editable
            logger.info('cell selection editor: no cell sets from the case: %s', exc)
        return out

    @staticmethod
    def _refill(combo, names):
        text = combo.currentText()
        combo.blockSignals(True)
        combo.clear()
        for name in names:
            combo.addItem(str(name))
        combo.setEditText(text)
        combo.blockSignals(False)

    def _regionChanged(self, *_):
        if self._loading:
            return
        self.loadSources(self._region.currentData() or '')
        self._scopeChanged()

    def _restrictChanged(self, *_):
        kind = self._restrict.currentData()
        self._scopeStack.setCurrentIndex([v for v, _l in SCOPE_CHOICES].index(kind))
        self._scopeStack.setVisible(kind != 'region')
        self._scopeChanged()

    def _scopeChanged(self, *_):
        self._definitionChanged()
        if self._loading or self._api is None:
            return
        self._scopeLine.setText(self.tr('Scope: counting…'))
        if self.isVisible():
            self._scopeTimer.start()

    # ------------------------------------------------------------ conditions
    def addCondition(self, condition: Optional[Condition] = None) -> ConditionRow:
        row = ConditionRow(self)
        self._rowsLayout.addWidget(row)
        self._rows.append(row)
        row.changed.connect(self._rowChanged)
        row.removeRequested.connect(self.removeCondition)
        if condition is not None:
            row.setCondition(condition)
        self._noConditions.setVisible(False)
        self._rowChanged()
        return row

    def removeCondition(self, row):
        if row in self._rows:
            self._rows.remove(row)
            self._rowsLayout.removeWidget(row)
            row.hide()
            row.deleteLater()
        self._noConditions.setVisible(not self._rows)
        self._rowChanged()

    def clearConditions(self):
        for row in list(self._rows):
            self.removeCondition(row)

    def quickEntry(self, text: str) -> Optional[ConditionRow]:
        """Add a row filled from ``text`` (e.g. ``mag(U) < 0.5``); None and the
        reason shown when it does not read."""
        try:
            entry = parseQuickEntry(text)
        except ValueError as exc:
            self._setError(str(exc))
            return None
        row = self.addCondition()
        row.fill(entry)
        self._setError('')
        return row

    def _quickTyped(self):
        if self.quickEntry(self._quick.text()) is not None:
            self._quick.clear()

    def _rowChanged(self, *_):
        self._refreshPointRow()
        self._definitionChanged()

    def _pointPolicyChanged(self, *_):
        if not self._loading:
            self._pointData = self._pointPolicy.currentData() or 'refuse'
        self._definitionChanged()

    def pointOnlyFields(self) -> list:
        names = []
        for row in self._rows:
            source = row.source()
            if source is not None and source.kind != 'cellVolume' and source.location == 'point' \
                    and source.label not in names:
                names.append(source.label)
        return names

    def _refreshPointRow(self):
        names = self.pointOnlyFields()
        self._pointRow.setVisible(bool(names))
        if names:
            self._pointNote.setText(self.tr('{0} exists only as point values. Cell values:').format(
                ', '.join(names)))

    # ------------------------------------------------------------ definition
    def definition(self) -> CellSelectionDefinition:
        """The definition the form describes; CellSelectionFormError when it does not parse."""
        kind = self._restrict.currentData()
        scope = Scope(kind=kind)
        if kind == 'cellZone':
            scope = Scope(kind=kind, zone=self._zone.currentText().strip())
        elif kind == 'cellSet':
            scope = Scope(kind=kind, cellSet=self._cellSet.currentText().strip())
        elif kind == 'box':
            corners = {}
            for corner in ('min', 'max'):
                values = []
                for axis in 'xyz':
                    text = self._boxEdits[(corner, axis)].text().strip()
                    try:
                        value = float(text)
                    except ValueError:
                        raise CellSelectionFormError(
                            f'Box {corner} {axis} must be a number (it is "{text}").') from None
                    if not math.isfinite(value):
                        raise CellSelectionFormError(f'Box {corner} {axis} must be a finite number.')
                    values.append(value)
                corners[corner] = tuple(values)
            scope = Scope(kind=kind, boxMin=corners['min'], boxMax=corners['max'])
        conditions = tuple(row.condition(i) for i, row in enumerate(self._rows, start=1))
        pointData = self._pointPolicy.currentData() if self.pointDataRowShown() else self._pointData
        return CellSelectionDefinition(region=self._region.currentData() or '', scope=scope,
                                       conditions=conditions,
                                       combine=self._combine.currentData() or 'all',
                                       pointData=pointData or 'refuse')

    def setDefinition(self, defn: CellSelectionDefinition):
        self._loading, was = True, self._loading
        try:
            self.loadSources(defn.region)
            if self._region.findData(defn.region) < 0:
                self._region.addItem(defn.region or self.tr('(single region)'), defn.region)
            self._region.setCurrentIndex(self._region.findData(defn.region))
            s = defn.scope
            self._restrict.setCurrentIndex(max(0, self._restrict.findData(s.kind)))
            self._zone.setEditText(s.zone)
            self._cellSet.setEditText(s.cellSet)
            for corner, values in (('min', s.boxMin), ('max', s.boxMax)):
                for axis, value in zip('xyz', values or (None, None, None)):
                    self._boxEdits[(corner, axis)].setText('' if value is None else numText(value))
            self._combine.setCurrentIndex(max(0, self._combine.findData(defn.combine)))
            self._pointData = defn.pointData
            self._pointPolicy.setCurrentIndex(max(0, self._pointPolicy.findData(defn.pointData)))
            self.clearConditions()
            for condition in defn.conditions:
                self.addCondition(condition)
        finally:
            self._loading = was
        self._refreshPointRow()
        self._definitionChanged()

    def _definitionChanged(self, *_):
        if self._loading:
            return
        try:
            defn = self.definition()
        except CellSelectionFormError as exc:
            self._describe.setText(self.tr('Definition: {0}').format(str(exc)))
            return
        text = None
        if self._api is not None:
            try:
                text = self._api.describe(defn)
            except Exception:
                logger.debug('cell selection editor: describe refused', exc_info=True)
        self._describe.setText(self.tr('Definition: {0}').format(text or cs.describe(defn)))

    # ------------------------------------------------------------ load
    def newSelection(self, region: Optional[str] = None, name: Optional[str] = None):
        """Start a new, unsaved selection of ``region`` (default: the first region)."""
        self._record, self._id = None, None
        self._lastReport = self._lastEvaluation = None
        self._loading, was = True, self._loading
        try:
            self.loadSources(region or '')
            first = region if region is not None else (self._regions[0] if self._regions else '')
            self._name.setText(name or self._freeName())
            self._restrict.setCurrentIndex(0)
            self._combine.setCurrentIndex(0)
            self._pointData = 'refuse'
            self._pointPolicy.setCurrentIndex(0)
            self.clearConditions()
            for edit in self._boxEdits.values():
                edit.setText('')
            self._zone.setEditText('')
            self._cellSet.setEditText('')
            self._region.setCurrentIndex(max(0, self._region.findData(first)))
        finally:
            self._loading = was
        self._resetOutputs()
        self._refreshUse()
        self._definitionChanged()
        self._scopeChanged()

    def _freeName(self) -> str:
        taken = set()
        if self._api is not None:
            try:
                taken = {str(_get(r, 'name', '')) for r in (self._api.list() or ())}
            except Exception:
                logger.debug('cell selection editor: list refused', exc_info=True)
        for i in range(1, 10000):
            name = f'cells-{i}'
            if name not in taken:
                return name
        return 'cells'

    def load(self, ref) -> bool:
        """Show a saved selection: its record, or its id (``<uuid>`` / ``scaffold:<uuid>``)."""
        record = ref
        if isinstance(ref, str):
            if self._api is None:
                self._setError(self.tr('The cell selection service is not available for this case.'))
                return False
            try:
                record = self._api.get(ref)
            except Exception as exc:
                self._setError(errorText(exc))
                return False
        try:
            defn = asDefinition(_get(record, 'definition'))
        except cs.DefinitionFormatError as exc:
            self._setError(str(exc))
            return False
        self._shownCount += 1        # FA-A57-8: a late answer for the previous selection is dropped
        job = self._jobs.pop('evaluate', None)
        if job is not None and hasattr(job, 'cancel'):
            try:
                job.cancel()
            except Exception:
                logger.debug('cell selection editor: cancel failed', exc_info=True)
        self._record = record
        self._id = str(_get(record, 'id', '') or '') or None
        self._name.setText(str(_get(record, 'name', '') or ''))
        self._lastReport = self._lastEvaluation = None
        self.setDefinition(defn)
        self._resetOutputs()
        self._setError('')
        self._refreshUse()
        self._scopeChanged()
        return True

    def _resetOutputs(self):
        self._readout.setText(self.tr('Press Evaluate to count the selected cells.'))
        self._notes.setText('')
        self._useStatus.setText('')
        self._table.setVisible(False)
        self._chartRow.setVisible(False)
        if self._chart is not None:
            self._chart.setVisible(False)

    # ------------------------------------------------------------ validation + save
    def validate(self) -> list:
        """Every reason the form cannot be stored (the model's and the API's)."""
        try:
            defn = self.definition()
        except CellSelectionFormError as exc:
            return [str(exc)]
        errors = []
        if not self.name():
            errors.append('Enter a name.')
        errors += cs.validate(defn)
        if errors or self._api is None:
            return errors or ['The cell selection service is not available for this case.']
        try:
            errors += messages(self._api.validate(defn, id=self._id, name=self.name()))
        except Exception as exc:
            errors.append(errorText(exc))
        return errors

    async def saveAsync(self) -> bool:
        errors = self.validate()
        if errors:
            self._refuse('\n'.join(errors))
            return False
        defn, name, api = self.definition(), self.name(), self._api
        try:
            if self._id is None:
                record = await resolve(api.create(defn, name=name))
            else:
                old = self._record
                etag = _get(old, 'etag')
                if name != str(_get(old, 'name', '')):
                    await resolve(api.rename(self._id, name, if_match=etag))
                    etag = _get(api.get(self._id), 'etag', None)
                if cs.encode(defn) != cs.encode(asDefinition(_get(old, 'definition'))):
                    # FA-RL4-1: set() takes the definition itself; a {'definition': ..} patch
                    # was refused as an unknown key, so a saved selection could not be edited.
                    await resolve(api.set(self._id, defn, if_match=etag))
                record = api.get(self._id)
        except Exception as exc:
            logger.info('cell selection editor: save refused: %s', exc)
            self._refuse(errorText(exc))
            return False
        self._record = record
        self._id = str(_get(record, 'id', '') or '') or self._id
        self._setError('')
        self._refreshUse()
        self.saved.emit(record)
        return True

    def save(self):
        return self._run(self.saveAsync(), 'save')

    def cancel(self):
        self.cancelPending()
        self.cancelled.emit()

    # ------------------------------------------------------------ jobs
    def _run(self, coro, action=''):
        """Run ``coro`` as a task on the running loop (the app); with no loop
        running (scripts), run it to completion."""
        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(coro)
        from foamflow.core_utils import tasks
        task = tasks.spawn(coro, owner=self, name=f'cell selection {action}'.strip())
        self._tasks.add(task)
        task.add_done_callback(self._tasks.discard)
        return task

    async def _job(self, action, call):
        """Start one API job and await it; its button is disabled meanwhile."""
        button = self._useButtons.get(action) or (self._evaluateButton if action == 'evaluate' else None)
        if button is not None:
            button.setEnabled(False)
        try:
            job = call()
            if hasattr(job, 'cancel') and not inspect.isawaitable(job):
                self._jobs[action] = job
            return await resolve(job)
        finally:
            self._jobs.pop(action, None)
            if button is not None:
                button.setEnabled(True)
            self._refreshUse()

    def cancelPending(self):
        """Cancel the running API jobs (the editor is closing)."""
        self._scopeTimer.stop()
        for job in list(self._jobs.values()):
            try:
                job.cancel()
            except Exception:
                logger.debug('cell selection editor: cancel failed', exc_info=True)
        self._jobs.clear()

    def runningJobs(self) -> dict:
        return dict(self._jobs)

    # ------------------------------------------------------------ preview
    async def evaluateAsync(self):
        """Evaluate the form's definition at the Preview time; shows and returns the answer."""
        if self._api is None:
            self._readout.setText(self.tr('Not available: the cell selection service is not available.'))
            return None
        try:
            defn = self.definition()
        except CellSelectionFormError as exc:
            self._readout.setText(str(exc))
            return None
        problems = cs.validate(defn)
        if problems:
            self._readout.setText('\n'.join(problems))
            return None
        self._readout.setText(self.tr('Evaluating…'))
        shown = self._shownCount
        try:
            evaluation = await self._job('evaluate', lambda: self._api.evaluate(
                defn, time=self.previewTime(), include_ids=False))
        except Exception as exc:
            if shown == self._shownCount:
                self._readout.setText(self.tr('Not available: {0}').format(errorText(exc)))
            return None
        if shown != self._shownCount:      # FA-A57-8: another selection is shown now
            return None
        self._lastEvaluation = evaluation
        self._readout.setText(readout(evaluation))
        notes = [str(n) for n in (_get(evaluation, 'notes', None) or ())]
        self._notes.setText('\n'.join(notes))
        self._showScope(evaluation)
        return evaluation

    def _showScope(self, evaluation):
        if str(_get(evaluation, 'status', '')) == 'unavailable' \
                and _get(evaluation, 'scopedCount', None) is None:
            self._scopeLine.setText(self.tr('Scope: not available ({0})').format(
                _get(evaluation, 'reason', '') or ''))
            return
        n = _get(evaluation, 'scopedCount', None)
        v = _get(evaluation, 'scopedVolume', None)
        if n is None or v is None:
            self._scopeLine.setText(self.tr('Scope: not available'))
            return
        self._scopeLine.setText(self.tr('Scope: {0}, {1} m3').format(_plural(int(n)), volumeText(v)))

    async def refreshScopeAsync(self):
        """Count the scope alone (the definition without its conditions)."""
        if self._api is None:
            return None
        try:
            defn = replace(self.definition(), conditions=())
        except CellSelectionFormError as exc:
            self._scopeLine.setText(self.tr('Scope: {0}').format(str(exc)))
            return None
        if cs.validate(defn):
            self._scopeLine.setText(self.tr('Scope: {0}').format(cs.validate(defn)[0]))
            return None
        self._scopeCount += 1
        request = self._scopeCount
        try:
            evaluation = await resolve(self._api.evaluate(defn, time=self.previewTime(), include_ids=False))
        except Exception as exc:
            if request == self._scopeCount:
                self._scopeLine.setText(self.tr('Scope: not available ({0})').format(errorText(exc)))
            return None
        if request != self._scopeCount:    # FA-A57-8: a newer scope request owns the line
            return None
        self._showScope(evaluation)
        return evaluation

    # ------------------------------------------------------------ use
    def _refreshUse(self):
        stored = self._id is not None and self._api is not None
        for key, button in self._useButtons.items():
            button.setEnabled(stored and key not in self._jobs)
        self._evaluateButton.setEnabled(self._api is not None and 'evaluate' not in self._jobs)
        self._saveButton.setEnabled(self._api is not None)
        if not stored and not self._useStatus.text():
            self._useStatus.setText(self.tr('Save the selection to use it.'))
        elif stored and self._useStatus.text() == self.tr('Save the selection to use it.'):
            self._useStatus.setText('')

    def _reportFieldNames(self) -> tuple:
        """The report's field texts, one per field condition: ``T`` for a scalar,
        ``mag(U)`` or ``U.y`` for a vector (the component the condition uses)."""
        names = []
        for row in self._rows:
            key = row.quantityKey()
            if key is None or key[0] != 'field':
                continue
            source = row.source()
            component = row.componentValue() if source is None or source.valueKind != 'scalar' else ''
            if source is not None and source.valueKind == 'vector' and not component:
                component = 'magnitude'
            text = (f'mag({key[1]})' if component == 'magnitude'
                    else f'{key[1]}.{component}' if component else key[1])
            if text not in names:
                names.append(text)
        return tuple(names)

    def showInGraphic(self):
        if self._id is None:
            return
        self.showRequested.emit(self._id)

    def _reportScope(self):
        """The times a report covers now: 'all' (Every time), the shown time,
        or the latest."""
        if self._exportAll.isChecked():
            return 'all'
        return [self.previewTime()] if self.previewTime() != LATEST else LATEST

    async def reportAsync(self, times=None):
        """Report the saved selection's quantities (``times``: 'latest', 'all' or a list)."""
        if self._id is None or self._api is None:
            return None
        if times is None:
            times = self._reportScope()
        self._useStatus.setText(self.tr('Computing the quantities…'))
        try:
            report = await self._job('report', lambda: self._api.report(
                self._id, fields=self._reportFieldNames(), times=times))
        except Exception as exc:
            self._useStatus.setText(self.tr('Not reported: {0}').format(errorText(exc)))
            return None
        self._lastReport = report
        self._lastReportScope = times               # FA-A79-10
        self._fillTable(reportRows(report))
        self._useStatus.setText('')
        return report

    def _fillTable(self, rows):
        fields = reportFields(rows)
        columns = [('time', None, 'Time'), ('status', None, 'Status'),
                   ('selectedCount', None, 'Cells selected'), ('scopedCount', None, 'Cells scoped'),
                   ('selectedVolume', None, 'Selected volume [m3]'),
                   ('scopedVolume', None, 'Scoped volume [m3]'),
                   ('fraction', None, 'Fraction of scope [%]')]
        units = {}
        for f in fields:
            unit = ''
            for row in rows:
                unit = str(_get(_fieldEntry(row, f), 'unit', '') or '') or unit
            units[f] = unit
            columns.append(('mean', f, f'Mean {f}' + (f' [{unit}]' if unit else '')))
            columns.append(('integral', f, f'Integral {f}' + (f' [{unit}·m3]' if unit else ' [m3]')))
        t = self._table
        t.clear()
        t.setColumnCount(len(columns))
        t.setRowCount(len(rows))
        t.setHorizontalHeaderLabels([self.tr(c[2]) for c in columns])
        for r, row in enumerate(rows):
            reason = str(_get(row, 'reason', '') or '')
            for c, (key, field, _title) in enumerate(columns):
                if key == 'time':
                    text = str(_get(row, 'time', ''))
                elif key == 'status':
                    text = str(_get(row, 'status', '') or '')
                else:
                    value = rowValue(row, key, field)
                    text = '' if value is None else (str(int(value)) if key.endswith('Count')
                                                     else f'{value:.6g}')
                item = QTableWidgetItem(text)
                if reason:
                    item.setToolTip(reason)
                t.setItem(r, c, item)
        t.setVisible(True)
        t.resizeColumnsToContents()
        self._chartQuantity.blockSignals(True)
        current = self._chartQuantity.currentData()
        self._chartQuantity.clear()
        for label, data in ([('Selected volume [m3]', ('selectedVolume', None)),
                             ('Fraction of scope [%]', ('fraction', None)),
                             ('Cells selected', ('selectedCount', None))]
                            + [(f'Mean {f}' + (f' [{units[f]}]' if units[f] else ''), ('mean', f)) for f in fields]):
            self._chartQuantity.addItem(self.tr(label), data)
        index = findData(self._chartQuantity, current)
        self._chartQuantity.setCurrentIndex(max(0, index))
        self._chartQuantity.blockSignals(False)

    async def plotAsync(self):
        """The report over every time, drawn as a line that breaks at unavailable times."""
        report = await self.reportAsync(times='all')
        if report is None:
            return None
        self._chartRow.setVisible(True)
        self._drawChart()
        return report

    def chartSeries(self):
        data = self._chartQuantity.currentData() or ('selectedVolume', None)
        return seriesOf(reportRows(self._lastReport), *data)

    def _drawChart(self):
        if self._lastReport is None or not self._chartRow.isVisibleTo(self):
            return
        xs, ys = self.chartSeries()
        try:
            import numpy as np
            import pyqtgraph as pg
            from foamflow.view.theming import chart_style
        except Exception:
            self._useStatus.setText(self.tr('The chart cannot be drawn here (no plotting library).'))
            return
        if self._chart is None:
            self._chart = pg.PlotWidget()
            self._chart.setObjectName(PREFIX + 'use.chart')
            self._chart.setMinimumHeight(180)
            self._chartHost.addWidget(self._chart)
        label = self._chartQuantity.currentText()
        chart_style.stylePlotWidget(self._chart, xLabel=self.tr('Time [s]'), yLabel=label)
        self._chart.clear()
        self._chart.plot(np.asarray(xs, dtype=float), np.asarray(ys, dtype=float),
                         pen=chart_style.seriesPen(0), symbol='o',
                         symbolBrush=chart_style.seriesColor(0), connect='finite')
        self._chart.setVisible(True)

    async def _askPath(self, title, suggested, pattern):
        """A save-file dialog shown with open() (no nested modal loop); '' when cancelled."""
        loop = asyncio.get_running_loop()
        future = loop.create_future()
        dialog = QFileDialog(self, title, suggested, pattern)
        dialog.setAcceptMode(QFileDialog.AcceptMode.AcceptSave)
        dialog.fileSelected.connect(lambda p: future.done() or future.set_result(p))
        dialog.rejected.connect(lambda: future.done() or future.set_result(''))
        dialog.open()
        try:
            return await future
        finally:
            dialog.deleteLater()

    async def exportCellsAsync(self, path=None):
        """Write the selected cells (VTU) of the saved selection at the Preview time
        (or every time when "Every time" is ticked)."""
        if self._id is None or self._api is None:
            return None
        if path is None:
            path = await self._askPath(self.tr('Export cells'), f'{self.name()}.vtu',
                                       self.tr('VTK unstructured grid (*.vtu)'))
            if not path:
                return None
        self._useStatus.setText(self.tr('Writing the cells…'))
        try:
            receipt = await self._job('exportCells', lambda: self._api.export_cells(
                self._id, path, time=self.previewTime(), all_times=self._exportAll.isChecked()))
        except Exception as exc:
            self._useStatus.setText(self.tr('Not written: {0}').format(errorText(exc)))
            return None
        self._useStatus.setText(self.tr('Wrote {0}').format(_writtenText(receipt, path)))
        return receipt

    async def exportQuantitiesAsync(self, path=None):
        """Write the last report (computed now when there is none) as CSV."""
        if self._id is None or self._api is None:
            return None
        report = self._lastReport
        if report is None or self.__dict__.get('_lastReportScope') != self._reportScope():
            # FA-A79-10: Every time (or the shown time) changed since the last report
            report = await self.reportAsync()
            if report is None:
                return None
        if path is None:
            path = await self._askPath(self.tr('Export quantities'), f'{self.name()}.csv',
                                       self.tr('CSV (*.csv)'))
            if not path:
                return None
        try:
            receipt = await self._job('exportQuantities',
                                      lambda: self._api.export_quantities(report, path, precision=6))
        except Exception as exc:
            self._useStatus.setText(self.tr('Not written: {0}').format(errorText(exc)))
            return None
        self._useStatus.setText(self.tr('Wrote {0}').format(_writtenText(receipt, path)))
        return receipt

    def runUse(self, key: str):
        """Start one Use action by key (the tree's context menu calls this)."""
        actions = {'show': lambda: self.showInGraphic(),
                   'report': lambda: self._run(self.reportAsync(), 'report'),
                   'plot': lambda: self._run(self.plotAsync(), 'plot'),
                   'exportCells': lambda: self._run(self.exportCellsAsync(), 'exportCells'),
                   'exportQuantities': lambda: self._run(self.exportQuantitiesAsync(), 'exportQuantities')}
        action = actions.get(key)
        return action() if action is not None else None

    # ------------------------------------------------------------ messages
    def _setError(self, text: str):
        self._error.setText(text)
        self._error.setVisible(bool(text))

    def _refuse(self, text: str):
        self._setError(text)
        self.failed.emit(text)

    def hideEvent(self, event):
        self._scopeTimer.stop()
        super().hideEvent(event)

    def closeEvent(self, event):
        self.cancelPending()
        super().closeEvent(event)


def _writtenText(receipt, path) -> str:
    if isinstance(receipt, (list, tuple)):          # export_cells: one receipt per time
        written = [_get(r, 'path', None) or path for r in receipt] or path
    else:
        written = _get(receipt, 'paths', None) or _get(receipt, 'path', None) or path
    if isinstance(written, (list, tuple)):
        return f'{len(written)} file(s)' if len(written) != 1 else str(written[0])
    return str(written)


# ---------------------------------------------------------------------------
# The command layer (S6-5 part d). The editor's API calls run as the operations
# results.cell_selections.<method> (commands/workspace/cell_selection_ops.py:
# CommandApi, used only with a project open); Show in a graphic and Cancel run
# workspace.cell_selection.show_in_graphic / .editor.cancel on the live editor
# (provider 'cell_selection'). The old bodies stay as ...Local.
import shiboken6 as _shiboken  # noqa: E402

from foamflow.commands.shell import host as _cmdHost  # noqa: E402
from foamflow.commands.workspace import cell_selection_ops as _cellOps  # noqa: E402

_CELL_PART = _cellOps.PART


def _isResultsApi(api) -> bool:
    """The Results API's own sub-API (not a stand-in a test builds)."""
    try:
        from foamflow.services.results_api.cell_selections import CellSelectionsAPI
    except Exception:
        return False
    return isinstance(api, CellSelectionsAPI)


def _cellCommands(editor) -> bool:
    """Route through the operations: a project is open and ``editor`` is the
    live one (the session's rule for the window, as the workspace page's)."""
    prov = _cmdHost.attached(_CELL_PART)
    return _cellOps.store_open() and prov is not None and prov.owns(editor)


class CellSelectionCommandHost:
    """The live cell selection editor, as seen by the command layer."""

    def __init__(self, editor):
        self._editor = editor

    def alive(self) -> bool:
        return _shiboken.isValid(self._editor)

    def owns(self, widget) -> bool:
        return widget is self._editor

    def state(self) -> dict:
        e = self._editor
        try:
            definition = cs.encode(e.definition())
        except (CellSelectionFormError, ValueError):
            definition = ''
        return {'id': e.selectionId(), 'name': e.name(), 'definition': definition,
                'readout': e.readoutText(), 'error': e.errorText(), 'use': e.useStatusText(),
                'conditions': len(e.conditionRows()),
                'buttons': {k: b.isEnabled() for k, b in sorted(e._useButtons.items())}}

    def showInGraphic(self) -> dict:
        from foamflow.commands.errors import PreconditionFailed
        e = self._editor
        if e.selectionId() is None:
            raise PreconditionFailed('save the selection first', reason='not_saved')
        e.showInGraphicLocal()
        return {'shown': True, 'id': e.selectionId()}

    def cancel(self) -> dict:
        self._editor.cancelLocal()
        return {'cancelled': True}


_CellSelectionEditorInitNoCommands = CellSelectionEditor.__init__


def _cellSelectionEditorInit(self, api=None, parent=None):
    if _isResultsApi(api):
        api = _cellOps.CommandApi(api)
    _CellSelectionEditorInitNoCommands(self, api=api, parent=parent)
    _cmdHost.attach(_CELL_PART, CellSelectionCommandHost(self))


_cellSelectionEditorInit.__wrapped__ = _CellSelectionEditorInitNoCommands
CellSelectionEditor.__init__ = _cellSelectionEditorInit
CellSelectionEditor.showInGraphicLocal = CellSelectionEditor.showInGraphic
CellSelectionEditor.cancelLocal = CellSelectionEditor.cancel


def _routedShowInGraphic(self):
    if self._id is None or not _cellCommands(self):
        return self.showInGraphicLocal()
    return _cmdHost.via(_CELL_PART, 'workspace.cell_selection.show_in_graphic', {}, self.showInGraphicLocal,
                        owner=self, log=logger)


def _routedCancel(self):
    if not _cellCommands(self):
        return self.cancelLocal()
    return _cmdHost.via(_CELL_PART, 'workspace.cell_selection.editor.cancel', {}, self.cancelLocal,
                        owner=self, log=logger)


_routedShowInGraphic.__name__, _routedShowInGraphic.__wrapped__ = 'showInGraphic', CellSelectionEditor.showInGraphicLocal
_routedCancel.__name__, _routedCancel.__wrapped__ = 'cancel', CellSelectionEditor.cancelLocal
_routedShowInGraphic.__qualname__ = 'CellSelectionEditor.showInGraphic'
_routedCancel.__qualname__ = 'CellSelectionEditor.cancel'
CellSelectionEditor.showInGraphic = _routedShowInGraphic
CellSelectionEditor.cancel = _routedCancel


# ---------------------------------------------------------------------------
# Step 4 S4 (2026-11-20).  Appended: the lines above are register-cited (FF-H712).
#
# FF-0472: New selection drops a running Evaluate as load() does (FA-A57-8): the
# shown count moves on, so a late answer for the previous selection is not shown
# on the new form, and the evaluate job is cancelled.
_newSelectionKeepingEvaluate = CellSelectionEditor.newSelection


def _newSelectionDroppingEvaluate(self, region: Optional[str] = None, name: Optional[str] = None):
    self._shownCount += 1
    job = self._jobs.pop('evaluate', None)
    if job is not None and hasattr(job, 'cancel'):
        try:
            job.cancel()
        except Exception:
            logger.debug('cell selection editor: cancel failed', exc_info=True)
    return _newSelectionKeepingEvaluate(self, region, name)


_newSelectionDroppingEvaluate.__name__ = 'newSelection'
_newSelectionDroppingEvaluate.__qualname__ = 'CellSelectionEditor.newSelection'
_newSelectionDroppingEvaluate.__wrapped__ = _newSelectionKeepingEvaluate
CellSelectionEditor.newSelection = _newSelectionDroppingEvaluate


# FF-0482: a save refused after part of it was written (the rename went through,
# the definition did not) leaves the editor on the stored record: it is read
# again, so the next Save neither renames twice nor sends the stale etag.
_saveAsyncKeepingStaleRecord = CellSelectionEditor.saveAsync


async def _saveAsyncRereadingRecord(self) -> bool:
    sid, api = self._id, self._api
    reached = not self.validate()   # a form the editor refuses itself reaches no store: nothing to re-read
    ok = await _saveAsyncKeepingStaleRecord(self)
    if not ok and reached and sid is not None and api is not None and self._id == sid:
        try:
            self._record = api.get(sid)
        except Exception:
            logger.debug('cell selection editor: the record was not read again', exc_info=True)
    return ok


_saveAsyncRereadingRecord.__name__ = 'saveAsync'
_saveAsyncRereadingRecord.__qualname__ = 'CellSelectionEditor.saveAsync'
_saveAsyncRereadingRecord.__wrapped__ = _saveAsyncKeepingStaleRecord
CellSelectionEditor.saveAsync = _saveAsyncRereadingRecord


# GW.6 lane E (widget audit 2026-12-07, results_ws/43, owner approved): Conditions in
# workflow order (Match, Quick entry + Add, + Add condition, the condition rows, then the
# hint line); the old 'Use' box split into 'Use it' (show, report, plot) and 'Export'
# (VTU, CSV, Every time under the two buttons it governs); the API's developer line
# '... -- rebind()' shown in user wording.  Appended, not moved (FF-H712); every widget
# and objectName stays.
_NO_CASE_TEXT = 'Open a case to evaluate this selection.'


def _gw6UserText(text):
    return _NO_CASE_TEXT if text and 'rebind()' in str(text) else text


def _gw6Layout(self):
    from PySide6.QtWidgets import QGroupBox, QHBoxLayout, QVBoxLayout
    conditions = self.findChild(QGroupBox, PREFIX + 'conditionsBox')
    layout = conditions.layout() if conditions is not None else None
    if layout is not None:
        # The rows are built in this order (match, quick entry, add): a row taken out
        # of its layout and put back with addItem has no owner, and Python frees it.
        self._rowsLayout.removeWidget(self._noConditions)
        layout.insertWidget(layout.indexOf(self._pointRow), self._noConditions)
    use = self.findChild(QGroupBox, PREFIX + 'useBox')
    if use is None:
        return
    use.setTitle(self.tr('Use it'))
    ul = use.layout()
    grid = layoutAt(ul, 0)
    b = self._useButtons
    for key in ('show', 'report', 'plot', 'exportCells', 'exportQuantities'):
        grid.removeWidget(b[key])
    for col, key in enumerate(('show', 'report', 'plot')):
        grid.addWidget(b[key], 0, col)
    ul.removeWidget(self._exportAll)
    export = QGroupBox(self.tr('Export'))
    export.setObjectName(PREFIX + 'exportBox')
    el = QVBoxLayout(export)
    row = QHBoxLayout()
    row.addWidget(b['exportCells'])
    row.addWidget(b['exportQuantities'])
    el.addLayout(row)
    el.addWidget(self._exportAll)
    outer = self.layout()
    outer.insertWidget(outer.indexOf(use) + 1, export)
    self._exportBox = export


_initGw6Plain = CellSelectionEditor.__init__


def _initGw6(self, *args, **kwargs):
    _initGw6Plain(self, *args, **kwargs)
    _gw6Layout(self)
    if 'rebind()' in self._error.text():
        self._setError(self._error.text())


_initGw6.__name__ = '__init__'
_initGw6.__qualname__ = 'CellSelectionEditor.__init__'
_initGw6.__wrapped__ = _initGw6Plain
from functools import update_wrapper; update_wrapper(_initGw6, _initGw6Plain)   # keep annotations (FF-0770)
CellSelectionEditor.__init__ = _initGw6

_setErrorGw6Plain = CellSelectionEditor._setError


def _setErrorGw6(self, text: str):
    _setErrorGw6Plain(self, _gw6UserText(text))


_setErrorGw6.__name__ = '_setError'
_setErrorGw6.__qualname__ = 'CellSelectionEditor._setError'
_setErrorGw6.__wrapped__ = _setErrorGw6Plain
from functools import update_wrapper; update_wrapper(_setErrorGw6, _setErrorGw6Plain)   # keep annotations (FF-0770)
CellSelectionEditor._setError = _setErrorGw6

_refuseGw6Plain = CellSelectionEditor._refuse


def _refuseGw6(self, text: str):
    _refuseGw6Plain(self, _gw6UserText(text))


_refuseGw6.__name__ = '_refuse'
_refuseGw6.__qualname__ = 'CellSelectionEditor._refuse'
_refuseGw6.__wrapped__ = _refuseGw6Plain
from functools import update_wrapper; update_wrapper(_refuseGw6, _refuseGw6Plain)   # keep annotations (FF-0770)
CellSelectionEditor._refuse = _refuseGw6

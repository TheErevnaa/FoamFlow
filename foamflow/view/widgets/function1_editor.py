#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""One editor for values that may vary: OpenFOAM 13 Function1 (decision D1).

``Function1Editor`` edits a scalar :class:`foamflow.base.function1.Function1`. It has one
type picker, one serialiser (``Function1.toOpenFOAM``) and one DB layout
(``Function1.toDB`` / ``fromDB``), so every host (boundary conditions, fvModels, thermo,
injection tables) agrees on what is stored and written.

Embed (the whole API)::

    from foamflow.base.function1 import Function1, HOSTED_TYPES
    from foamflow.view.widgets.function1_editor import Function1Editor

    ed = Function1Editor(self.tr('Flow rate [m3/s]'), parent, types=HOSTED_TYPES,
                         xLabel=self.tr('Time [s]'))
    form.addRow(ed)                          # it is a plain QWidget
    ed.load(Function1.fromDB(db, xpath))     # or ed.load(Function1(...))
    f = ed.validate()                        # ValueError naming the label, or the Function1
    with CoreDB() as w:
        f.toDB(w, xpath)                     # xpath: an element of XSD function1ScalarType
    entry = Function1.fromDB(db, xpath).toOpenFOAM()   # the writer: the keyword's value

``types`` limits the types offered at the top level (default: every type). ``HOSTED_TYPES``
leaves out ``tableFile`` (it needs the case-file input, decision D2) and ``coded`` (decision
D3). Wrapper types (repeat, shift, add, normalise) nest another editor; nesting stops at
``MAX_DEPTH`` levels, below which only plain types are offered. Pages are built on first
use, so nesting stays cheap. ``xLabel`` names the argument (time by default; a distance,
a temperature ...).

uniformTable and nonUniformTable refuse unit conversions (UniformTable1.C:44,
NonUniformTable1.C:52): they are for cases whose time unit is the second.

``Function2Editor(valueLabel, parent, xLabel=, yLabel=)`` edits a scalar
:class:`foamflow.base.function2.Function2` of (x, y) the same way: ``load(f)``,
``toFunction2()``, ``validate()``; store it with ``storeFunction2`` in an element of XSD
``function2ScalarType``. Its Function1 children (function1, product, radial) are
Function1Editors; ``scale`` nests two Function2Editors that do not offer scale again.
"""

from PySide6.QtWidgets import (
    QWidget, QComboBox, QLineEdit, QFormLayout, QVBoxLayout, QStackedWidget, QGroupBox,
    QTableWidget, QTableWidgetItem, QPushButton, QHBoxLayout, QPlainTextEdit, QHeaderView,
    QSpinBox,
)

from foamflow.base.function1 import (
    Function1, Function1Type, RAMP_TYPES, RAMP_NAMES, RAMP_SHAPE_NAMES, CHILD_KEYS,
    TABLE_OUT_OF_BOUNDS, TABLE_INTERPOLATION, HOSTED_TYPES, childStandardUnits, typesForUnits,
)
from foamflow.base.function2 import Function2, Function2Type, F2_CHILDREN

# How many wrapper levels may nest: the top editor (depth 0) and its children (depth 1) may
# pick a wrapper; an editor at MAX_DEPTH offers only plain types.
MAX_DEPTH = 2

_SIMPLE_FORMS = {
    Function1Type.SQUARE: [('Amplitude', 'amplitude'), ('Frequency', 'frequency'),
                           ('Level', 'level'), ('Mark/Space', 'markSpace'), ('Start', 'start')],
    Function1Type.SCALE: [('Start', 'start'), ('Duration', 'duration'), ('Value', 'value')],
    Function1Type.SINE: [('Amplitude', 'amplitude'), ('Frequency', 'frequency'),
                         ('Level', 'level'), ('Start', 'start')],
    Function1Type.REVERSE_RAMP: [('Start', 'start'), ('Duration', 'duration')],
    Function1Type.SQUARE_PULSE: [('Start', 'start'), ('Duration', 'duration')],
    Function1Type.POLYNOMIAL: [('Coefficients (increasing power)', 'coeffs')],
    Function1Type.TABLE_FILE: [('File', 'file'), ('Format', 'format'), ('Header lines', 'nHeaderLine'),
                               ('Reference column', 'refColumn'), ('Columns', 'columns'),
                               ('Separator', 'separator'), ('Merge separators', 'mergeSeparators'),
                               ('Out of bounds', 'outOfBounds'),
                               ('Interpolation', 'interpolationScheme')],
    Function1Type.REPEAT: [('Period', 'period'), ('Frequency (instead of period)', 'frequency'),
                           ('Start', 'start')],
    Function1Type.SHIFT: [('Start', 'start')],
    Function1Type.NORMALISE: [('Bounds (min max)', 'bounds')],
    Function1Type.CODED: [('Name', 'name')],
}
for _t in RAMP_TYPES:
    _SIMPLE_FORMS[_t] = [('Start', 'start'), ('Duration', 'duration')]

_COMBO_ORDER = (
    Function1Type.CONSTANT, Function1Type.TABLE, Function1Type.SQUARE,
    Function1Type.SCALE, Function1Type.SINE,
) + RAMP_TYPES + (
    Function1Type.REVERSE_RAMP, Function1Type.POLYNOMIAL, Function1Type.TABLE_FILE,
    Function1Type.REPEAT, Function1Type.SHIFT, Function1Type.ADD,
    Function1Type.NORMALISE, Function1Type.CODED,
    Function1Type.SQUARE_PULSE, Function1Type.UNIFORM_TABLE, Function1Type.NON_UNIFORM_TABLE,
)

_LABELS = {
    Function1Type.CONSTANT: 'Constant',
    Function1Type.TABLE: 'Table',
    Function1Type.SQUARE: 'Square wave',
    Function1Type.SCALE: 'Scaled value',
    Function1Type.SINE: 'Sine wave',
    Function1Type.LINEAR_RAMP: 'Linear ramp',
    Function1Type.QUADRATIC_RAMP: 'Quadratic ramp',
    Function1Type.HALF_COSINE_RAMP: 'Half cosine ramp',
    Function1Type.QUARTER_COSINE_RAMP: 'Quarter cosine ramp',
    Function1Type.QUARTER_SINE_RAMP: 'Quarter sine ramp',
    Function1Type.EXPONENTIAL_SQR_RAMP: 'Exponential of the square ramp',
    Function1Type.REVERSE_RAMP: 'Reversed ramp',
    Function1Type.POLYNOMIAL: 'Polynomial',
    Function1Type.TABLE_FILE: 'Table from file',
    Function1Type.REPEAT: 'Repeat',
    Function1Type.SHIFT: 'Shift',
    Function1Type.ADD: 'Sum of two',
    Function1Type.NORMALISE: 'Normalise',
    Function1Type.CODED: 'Coded',
    Function1Type.SQUARE_PULSE: 'Square pulse',
    Function1Type.UNIFORM_TABLE: 'Uniform table',
    Function1Type.NON_UNIFORM_TABLE: 'Non-uniform table',
}

_CHILD_LABELS = {'value': 'Function', 'value1': 'First function', 'value2': 'Second function'}


def _wrapper(t):
    return t in CHILD_KEYS and t != Function1Type.SCALE


class _Grid(QWidget):
    """A table of rows with Add Row / Remove Row, the idiom of the table pages."""

    def __init__(self, headers, objectPrefix, parent=None):
        super().__init__(parent)
        v = QVBoxLayout(self)
        v.setContentsMargins(0, 0, 0, 0)
        self.table = QTableWidget(0, len(headers))
        self.table.setHorizontalHeaderLabels(headers)
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.Stretch)
        self.table.setMinimumHeight(120)
        v.addWidget(self.table)
        btns = QHBoxLayout()
        addBtn = QPushButton(self.tr('Add Row'))
        addBtn.setObjectName(objectPrefix + 'AddBtn')
        rmBtn = QPushButton(self.tr('Remove Row'))
        rmBtn.setObjectName(objectPrefix + 'RmBtn')
        addBtn.clicked.connect(lambda: self.table.insertRow(self.table.rowCount()))
        rmBtn.clicked.connect(lambda: self.table.removeRow(self.table.currentRow())
                              if self.table.currentRow() >= 0 else None)
        btns.addWidget(addBtn)
        btns.addWidget(rmBtn)
        btns.addStretch()
        v.addLayout(btns)

    def setRows(self, rows):
        self.table.setRowCount(0)
        for row in rows:
            r = self.table.rowCount()
            self.table.insertRow(r)
            for c, text in enumerate(row):
                self.table.setItem(r, c, QTableWidgetItem(str(text)))

    def rows(self):
        out = []
        for r in range(self.table.rowCount()):
            cells = [self.table.item(r, c) for c in range(self.table.columnCount())]
            texts = [c.text().strip() if c else '' for c in cells]
            if any(texts):
                out.append(tuple(texts))
        return out


class Function1Editor(QWidget):
    """Edits one scalar Function1. See the module docstring for the API."""

    def __init__(self, valueLabel='Value', parent=None, nested=False, *, types=None, xLabel='t',
                 depth=None, standardUnits=True, objectPrefix=''):
        super().__init__(parent); self._op = objectPrefix  # noqa: E702 -- T6-RB3, line-neutral (FF-H712)
        self._valueLabel = valueLabel
        # RV-BC-3: False when the host reads the value in non-standard units (omega1.C:54-60)
        self._standardUnits = standardUnits
        self._xLabel = xLabel
        self._depth = depth if depth is not None else (1 if nested else 0)
        self._nested = self._depth > 0

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)

        self._typeCombo = QComboBox()
        self._typeCombo.setObjectName('typeCombo')
        offered = tuple(types) if types is not None else (_COMBO_ORDER if self._depth == 0 else HOSTED_TYPES)
        offered = typesForUnits(offered, standardUnits)  # RV-BC-3: Function1UnitConversions.C:99-112
        for t in _COMBO_ORDER:
            if t not in offered:
                continue
            # an editor at the depth limit does not nest a further wrapper
            if self._depth >= MAX_DEPTH and _wrapper(t):
                continue
            self._typeCombo.addItem(f'{self.tr(_LABELS[t])} ({t.value})', t)
        self._typeCombo.currentIndexChanged.connect(self._onTypeChanged)
        root.addWidget(self._typeCombo)

        self._stack = QStackedWidget()
        root.addWidget(self._stack)

        self._fields = {}    # (type, key) -> QLineEdit
        self._pageIndex = {}
        self._children = {}  # (type, key) -> nested Function1Editor
        self._extra = {}     # (type, key) -> QComboBox / QPlainTextEdit
        self._grids = {}     # type -> _Grid

        self._onTypeChanged()

    def offeredTypes(self):
        return [self._typeCombo.itemData(i) for i in range(self._typeCombo.count())]

    # ── pages, built on first use ───────────────────────────────────────────
    def _ensurePage(self, t):
        if t in self._pageIndex:
            return self._pageIndex[t]
        if t == Function1Type.TABLE:
            index = self._addTablePage()
        elif t == Function1Type.NON_UNIFORM_TABLE:
            index = self._addGridPage(t, [self._xLabel, self._valueLabel], 'nonUniformTable')
        elif t == Function1Type.UNIFORM_TABLE:
            index = self._addGridPage(t, [self._valueLabel], 'uniformTable',
                                      rows=[(self.tr('Low (first value at)'), 'low'),
                                            (self.tr('High (last value at)'), 'high')])
        elif t == Function1Type.CONSTANT:
            index = self._addForm(t, [(self._valueLabel, 'constant')])
        else:
            index = self._addForm(t, _SIMPLE_FORMS.get(t, []))
        self._pageIndex[t] = index
        return index

    def _addForm(self, t, rows):
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(0, 0, 0, 0)
        if t == Function1Type.REVERSE_RAMP:
            combo = QComboBox()
            combo.setObjectName('function1_reverseRamp_ramp')
            combo.addItems(list(RAMP_SHAPE_NAMES))
            self._extra[(t, 'ramp')] = combo
            form.addRow(self.tr('Ramp'), combo)
        for label, key in rows:
            edit = QLineEdit()
            edit.setObjectName(f'function1_{t}_{key}')
            self._fields[(t, key)] = edit
            form.addRow(self.tr(label), edit)
        if t == Function1Type.SCALE:
            combo = QComboBox()
            combo.setObjectName('function1_scale_shape')
            combo.addItem('squarePulse')
            combo.addItems(list(RAMP_NAMES))
            self._extra[(t, 'shape')] = combo
            form.addRow(self.tr('Scale shape'), combo)
        if t == Function1Type.CODED:
            for key, label in (('codeInclude', 'Code include'), ('code', 'Code')):
                box = QPlainTextEdit()
                box.setObjectName(f'function1_coded_{key}')
                box.setMaximumHeight(90)
                self._extra[(t, key)] = box
                form.addRow(self.tr(label), box)
        if _wrapper(t):
            for key in CHILD_KEYS.get(t, ()):
                box = QGroupBox(self.tr(_CHILD_LABELS.get(key, key)) + f' ({key})')
                v = QVBoxLayout(box)
                child = Function1Editor(self._valueLabel, depth=self._depth + 1, xLabel=self._xLabel,
                                        standardUnits=childStandardUnits(t, self._standardUnits), objectPrefix=self._op and f'{self._op}function1_{t.value}_{key}_')
                child.setObjectName(f'function1_{t.value}_{key}')
                self._children[(t, key)] = child
                v.addWidget(child)
                form.addRow(box)
        return self._stack.addWidget(page)

    def _addTablePage(self):
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        grid = _Grid([self._xLabel, self._valueLabel], 'addTablePage')
        self._grids[Function1Type.TABLE] = grid
        self._table = grid.table
        v.addWidget(grid)
        form = QFormLayout()
        oob = QComboBox()
        oob.setObjectName('function1_table_outOfBounds')
        oob.addItem(self.tr('Hold the end values (clamp, default)'), '')
        for name in TABLE_OUT_OF_BOUNDS:
            if name != 'clamp':
                oob.addItem(name, name)
        scheme = QComboBox()
        scheme.setObjectName('function1_table_interpolationScheme')
        scheme.addItem(self.tr('Linear (default)'), '')
        for name in TABLE_INTERPOLATION:
            if name != 'linear':
                scheme.addItem(name, name)
        self._extra[(Function1Type.TABLE, 'outOfBounds')] = oob
        self._extra[(Function1Type.TABLE, 'interpolationScheme')] = scheme
        form.addRow(self.tr('Outside the table'), oob)
        form.addRow(self.tr('Interpolation'), scheme)
        v.addLayout(form)
        return self._stack.addWidget(page)

    def _addGridPage(self, t, headers, prefix, rows=()):
        page = QWidget()
        v = QVBoxLayout(page)
        v.setContentsMargins(0, 0, 0, 0)
        if rows:
            form = QFormLayout()
            for label, key in rows:
                edit = QLineEdit()
                edit.setObjectName(f'function1_{t}_{key}')
                self._fields[(t, key)] = edit
                form.addRow(label, edit)
            v.addLayout(form)
        grid = _Grid(headers, prefix)
        self._grids[t] = grid
        v.addWidget(grid)
        return self._stack.addWidget(page)

    def _onTypeChanged(self):
        t = self._typeCombo.currentData()
        if t is not None:
            self._stack.setCurrentIndex(self._ensurePage(t))

    # ── value access ────────────────────────────────────────────────────────
    def load(self, function1: Function1):
        idx = self._typeCombo.findData(function1.type)
        self._typeCombo.setCurrentIndex(idx if idx >= 0 else 0)
        t = self._typeCombo.currentData()
        if t != function1.type:
            return   # a type this editor does not offer: keep the first offered one
        self._ensurePage(t)
        for (tt, key), edit in self._fields.items():
            if tt == t:
                edit.setText(str(function1.params.get(key, '')))
        ramp = self._extra.get((t, 'ramp'))
        if ramp is not None:
            ramp.setCurrentText(str(function1.params.get('ramp', 'linearRamp')))
        for key in ('codeInclude', 'code'):
            box = self._extra.get((t, key))
            if box is not None:
                box.setPlainText(str(function1.params.get(key, '')))
        for key in ('outOfBounds', 'interpolationScheme'):
            combo = self._extra.get((t, key))
            if combo is not None:
                combo.setCurrentIndex(max(combo.findData(str(function1.params.get(key, ''))), 0))
        shape = self._extra.get((t, 'shape'))
        if shape is not None:
            sc = function1.children.get('scale')
            shape.setCurrentText(sc.type.value if sc is not None else 'squarePulse')
            if sc is not None:
                for k in ('start', 'duration'):
                    self._fields[(t, k)].setText(str(sc.params.get(k, '')))
        for (tt, key), child in self._children.items():
            if tt == t and key in function1.children:
                child.load(function1.children[key])
        grid = self._grids.get(t)
        if grid is not None:
            if t == Function1Type.UNIFORM_TABLE:
                grid.setRows([(v,) for v in str(function1.params.get('values', '')).split()])
            else:
                grid.setRows(function1.table)
        self._onTypeChanged()

    def toFunction1(self) -> Function1:
        t = self._typeCombo.currentData()
        params = {}
        for (tt, key), edit in self._fields.items():
            if tt == t and edit.text().strip():
                params[key] = edit.text().strip()
        ramp = self._extra.get((t, 'ramp'))
        if ramp is not None:
            params['ramp'] = ramp.currentText()
        for key in ('codeInclude', 'code'):
            box = self._extra.get((t, key))
            if box is not None and box.toPlainText().strip():
                params[key] = box.toPlainText().strip()
        for key in ('outOfBounds', 'interpolationScheme'):
            combo = self._extra.get((t, key))
            if combo is not None and combo.currentData():
                params[key] = combo.currentData()
        children = {}
        shape = self._extra.get((t, 'shape'))
        if shape is not None and shape.currentText() != 'squarePulse':
            ramp_params = {k: params.pop(k) for k in ('start', 'duration') if k in params}
            children['scale'] = Function1(type=Function1Type(shape.currentText()), params=ramp_params)
        for (tt, key), child in self._children.items():
            if tt == t:
                children[key] = child.toFunction1()
        table = []
        grid = self._grids.get(t)
        if grid is not None:
            if t == Function1Type.UNIFORM_TABLE:
                values = [r[0] for r in grid.rows() if r[0]]
                if values:
                    params['values'] = ' '.join(values)
            else:
                table = [(r[0], r[1]) for r in grid.rows()]
        return Function1(type=t, params=params, table=table, children=children)

    def validate(self) -> Function1:
        """The edited Function1, or ValueError naming the value label (OpenFOAM 13's checks)."""
        f = self.toFunction1()
        f.validate(self._valueLabel, standardUnits=self._standardUnits)
        return f


# ── Function2 (decision D1, step 4) ─────────────────────────────────────────
_F2_LABELS = {
    Function2Type.CONSTANT: 'Constant',
    Function2Type.ZERO: 'Zero',
    Function2Type.ONE: 'One',
    Function2Type.FUNCTION1: 'Varies with one argument',
    Function2Type.PRODUCT: 'Product of two Function1s',
    Function2Type.RADIAL: 'Radial',
    Function2Type.SCALE: 'Scaled',
    Function2Type.UNIFORM_TABLE: 'Uniform table',
}


class Function2Editor(QWidget):
    """Edits one scalar Function2 of (x, y). See the module docstring for the API."""

    def __init__(self, valueLabel='Value', parent=None, *, xLabel='x', yLabel='y', depth=0):
        super().__init__(parent)
        self._valueLabel = valueLabel
        self._xLabel, self._yLabel = xLabel, yLabel
        self._depth = depth

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self._typeCombo = QComboBox()
        self._typeCombo.setObjectName('function2TypeCombo')
        for t in Function2Type:
            # a nested Function2 (inside scale) does not nest a further scale
            if t == Function2Type.SCALE and depth >= 1:
                continue
            self._typeCombo.addItem(f'{self.tr(_F2_LABELS[t])} ({t.value})', t)
        self._typeCombo.currentIndexChanged.connect(self._onTypeChanged)
        root.addWidget(self._typeCombo)
        self._stack = QStackedWidget()
        root.addWidget(self._stack)

        self._pageIndex = {}
        self._fields = {}    # (type, key) -> QLineEdit
        self._children = {}  # (type, key) -> Function1Editor / Function2Editor
        self._argument = None
        self._grid = None
        self._columns = None
        self._onTypeChanged()

    def offeredTypes(self):
        return [self._typeCombo.itemData(i) for i in range(self._typeCombo.count())]

    def _ensurePage(self, t):
        if t in self._pageIndex:
            return self._pageIndex[t]
        page = QWidget()
        form = QFormLayout(page)
        form.setContentsMargins(0, 0, 0, 0)
        if t == Function2Type.CONSTANT:
            self._addField(form, t, self._valueLabel, 'constant')
        elif t == Function2Type.FUNCTION1:
            self._argument = QComboBox()
            self._argument.setObjectName('function2_function1_argument')
            self._argument.addItem(self._xLabel, 'x')
            self._argument.addItem(self._yLabel, 'y')
            form.addRow(self.tr('Varies with'), self._argument)
            self._addChild1(form, t, 'value', self._xLabel)
        elif t == Function2Type.PRODUCT:
            self._addChild1(form, t, 'value1', self._xLabel)
            self._addChild1(form, t, 'value2', self._yLabel)
        elif t == Function2Type.RADIAL:
            self._addChild1(form, t, 'value', 'r = sqrt(x^2 + y^2)')
        elif t == Function2Type.SCALE:
            for key in F2_CHILDREN[t]:
                box = QGroupBox(key)
                v = QVBoxLayout(box)
                child = Function2Editor(self._valueLabel, xLabel=self._xLabel, yLabel=self._yLabel,
                                        depth=self._depth + 1)
                child.setObjectName(f'function2_scale_{key}')
                self._children[(t, key)] = child
                v.addWidget(child)
                form.addRow(box)
        elif t == Function2Type.UNIFORM_TABLE:
            self._addField(form, t, self.tr('Low ({0} {1})').format(self._xLabel, self._yLabel), 'low')
            self._addField(form, t, self.tr('High ({0} {1})').format(self._xLabel, self._yLabel), 'high')
            self._columns = QSpinBox()
            self._columns.setObjectName('function2_uniformTable_columns')
            self._columns.setRange(2, 100)
            form.addRow(self.tr('Columns (values along {0})').format(self._yLabel), self._columns)
            self._grid = _Grid([], 'function2UniformTable')
            self._setColumns(2)
            self._columns.valueChanged.connect(self._setColumns)
            form.addRow(self._grid)
        index = self._stack.addWidget(page)
        self._pageIndex[t] = index
        return index

    def _addField(self, form, t, label, key):
        edit = QLineEdit()
        edit.setObjectName(f'function2_{t.value}_{key}')
        self._fields[(t, key)] = edit
        form.addRow(label, edit)

    def _addChild1(self, form, t, key, argLabel):
        box = QGroupBox(key)
        v = QVBoxLayout(box)
        child = Function1Editor(self._valueLabel, types=HOSTED_TYPES, xLabel=argLabel, depth=1)
        child.setObjectName(f'function2_{t.value}_{key}')
        self._children[(t, key)] = child
        v.addWidget(child)
        form.addRow(box)

    def _setColumns(self, n):
        table = self._grid.table
        table.setColumnCount(n)
        table.setHorizontalHeaderLabels([f'{self._yLabel} {i + 1}' for i in range(n)])

    def _onTypeChanged(self):
        t = self._typeCombo.currentData()
        if t is not None:
            self._stack.setCurrentIndex(self._ensurePage(t))

    # ── value access ────────────────────────────────────────────────────────
    def load(self, function2: Function2):
        idx = self._typeCombo.findData(function2.type)
        if idx < 0:
            return
        self._typeCombo.setCurrentIndex(idx)
        t = function2.type
        self._ensurePage(t)
        for (pt, key), edit in self._fields.items():
            if pt == t:
                edit.setText(str(function2.params.get(key, '')))
        if t == Function2Type.FUNCTION1:
            self._argument.setCurrentIndex(1 if function2.params.get('argument') == 'y' else 0)
        if t == Function2Type.UNIFORM_TABLE:
            n = max([len(r) for r in function2.table] + [2])
            self._columns.setValue(n)
            self._setColumns(n)
            self._grid.setRows(function2.table)
        for (pt, key), child in self._children.items():
            if pt == t and key in function2.children:
                child.load(function2.children[key])

    def toFunction2(self) -> Function2:
        t = self._typeCombo.currentData()
        params = {key: edit.text().strip() for (pt, key), edit in self._fields.items() if pt == t}
        table, children = [], {}
        if t == Function2Type.FUNCTION1:
            params['argument'] = self._argument.currentData()
        if t == Function2Type.UNIFORM_TABLE:
            table = list(self._grid.rows())
        for (pt, key), child in self._children.items():
            if pt == t:
                children[key] = child.toFunction1() if isinstance(child, Function1Editor) \
                    else child.toFunction2()
        return Function2(type=t, params=params, table=table, children=children)

    def validate(self) -> Function2:
        """The edited Function2, or ValueError naming the value label (OpenFOAM 13's checks)."""
        f = self.toFunction2()
        f.validate(self._valueLabel)
        return f


# --- App API (agent WID): validate() runs widgets.function1.check / widgets.function2.check ---
# The host calls validate() on OK. With a project open, the top-level editor (a nested editor is
# validated with its parent) hands its value to the operation; the operation's refusal is the
# editor's ValueError, with the same text. No project, a nested editor, or a refusal the editor
# did not make (a value the operation cannot read): as before. The old methods stay as
# validateLocal (__wrapped__).
def _projectOpen() -> bool:
    try:
        from foamflow.coredb.project import Project
        return Project.instance() is not None
    except Exception:  # noqa: BLE001 - Project.instance() asserts when none is open
        return False


def _checkThrough(op, field, params):
    """True: the operation accepted; a str: its refusal of ``field`` (the editor's message);
    None: no answer to use (refused otherwise, or not run)."""
    from foamflow.commands import execute
    res = execute(op, params)
    if res['ok']:
        return True if res['result'] is not None else None
    errors = ((res['error'].get('details') or {}).get('errors') or [])
    if res['error'].get('code') == 'validation_failed' and len(errors) == 1 \
            and errors[0].get('field') == field and errors[0].get('code') == 'out_of_range':
        return errors[0].get('message') or ''
    return None


def _validate1(self):
    if self._depth or not _projectOpen():
        return self.validateLocal()
    from foamflow.commands.widgets.function_rules import as_dict
    f = self.toFunction1()
    got = _checkThrough('widgets.function1.check', 'function1', {
        'function1': as_dict(f), 'label': self._valueLabel or 'Value', 'standard_units': bool(self._standardUnits),
        'types': [t.value for t in self.offeredTypes()]})
    if got is None:
        return self.validateLocal()
    if got is not True:
        raise ValueError(got)
    return f


def _validate2(self):
    if getattr(self, '_depth', 0) or not _projectOpen():
        return self.validateLocal()
    from foamflow.commands.widgets.function_rules import as_dict
    f = self.toFunction2()
    got = _checkThrough('widgets.function2.check', 'function2',
                        {'function2': as_dict(f), 'label': self._valueLabel or 'Value'})
    if got is None:
        return self.validateLocal()
    if got is not True:
        raise ValueError(got)
    return f


for _cls, _fn in ((Function1Editor, _validate1), (Function2Editor, _validate2)):
    _cls.validateLocal = _cls.validate
    _fn.__name__ = 'validate'
    _fn.__qualname__ = f'{_cls.__name__}.validate'
    _fn.__doc__ = _cls.validateLocal.__doc__
    _fn.__wrapped__ = _cls.validateLocal
    _cls.validate = _fn
del _cls, _fn


# T6-RB3: a host that embeds two editors (bc:FLOW_RATE_INLET: flow rate and swirl speed) gives each
# an `objectPrefix`; every inner widget then carries that prefix, so `typeCombo`, the table combos and
# the grid buttons are addressed apart. The literals above stay as they are (the source scans read
# them); the prefix is applied once a page is built. A nested editor names its own widgets: it gets
# `<prefix>function1_<type>_<key>_` from its parent. '' (the default) changes nothing.
def _prefixObjectNames(self, root):
    stack = [root]
    while stack:
        w = stack.pop()
        for c in w.children():
            if not isinstance(c, QWidget):
                continue
            name = c.objectName()
            if name and not name.startswith('qt_') and not name.startswith(self._op):
                c.setObjectName(self._op + name)
            if not isinstance(c, Function1Editor):
                stack.append(c)


_ensurePageBeforeRB3 = Function1Editor._ensurePage


def _ensurePageRB3(self, t):
    index = _ensurePageBeforeRB3(self, t)
    if getattr(self, '_op', ''):
        if not self._typeCombo.objectName().startswith(self._op):
            self._typeCombo.setObjectName(self._op + self._typeCombo.objectName())
        _prefixObjectNames(self, self._stack.widget(index))
    return index


Function1Editor._ensurePage = _ensurePageRB3

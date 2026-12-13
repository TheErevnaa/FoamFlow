#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Shared OpenFOAM Function1 model + serialiser (Phase-1 foundation).

A single canonical representation for a scalar OpenFOAM ``Function1`` entry, used
by boundary conditions (crank-angle / time tables), DPM injection flow-rate
profiles, and fvModels source rates. The serialiser emits the exact OpenFOAM
forms the writers already consume:

  * ``constant``  -> a bare scalar (Function1 constant shorthand)
  * ``table``     -> ``('table', [[t0, v0], [t1, v1], ...])`` -> ``table ( (t v) ... )``
  * ``square``    -> ``{ type square; amplitude; frequency; level; markSpace; }``
  * ``scale``     -> ``{ type scale; scale squarePulse; start; duration; value; }``
    (the v13 filter / injection ramp idiom)
  * ``sine``      -> ``{ type sine; amplitude; frequency; level; }``

R2-fix5 GBCS (BFS-075/076/077) adds the remaining v13 Function1 families
(src/OpenFOAM/primitives/functions/Function1, registered in makeFunction1s.C):
the six ramps and ``reverseRamp``, ``polynomial``, a ``table`` read from file,
and the compound ``repeat`` / ``shift`` / ``add`` / ``normalise`` and ``coded``
forms. A compound form carries its inner Function1(s) in ``children``.

Keeping this in one place means a future ``Function1Editor`` widget and every
writer agree on the DB layout and the emitted dictionary.

D1 (one editor for values that may vary) adds ``squarePulse``, ``uniformTable``,
``nonUniformTable`` and the inline-table options ``outOfBounds`` /
``interpolationScheme``, plus :meth:`Function1.validate`. How to use it from a host:

  * store:  an element of XSD type ``function1ScalarType`` (or ``function1ChildType``);
    ``f.toDB(db, xpath)`` inside ``with CoreDB()``, ``Function1.fromDB(db, xpath)``;
  * check:  ``f.validate('Flow rate')`` raises ValueError with the label, before saving;
  * write:  ``entry = f.toOpenFOAM()`` is the value of the dictionary keyword
    (a bare scalar, a ``('table', rows)`` stream form, or a ``{type ...}`` sub-dictionary,
    the form ``Function1::New`` prefers, Function1/Function1New.C:39-60).
  * edit:   ``foamflow.view.widgets.function1_editor.Function1Editor`` (see its docstring).
  * host:   ``storeFunction1(db, parent, leaf, f)`` / ``loadFunction1(db, xpath)`` /
    ``function1Entry(db, xpath)`` for an optional element (absent = the old plain value).

Function2 (a function of two arguments) lives in ``foamflow.base.function2``.
"""

from dataclasses import dataclass, field
from enum import Enum


class Function1Type(Enum):
    CONSTANT = 'constant'
    TABLE = 'table'
    SQUARE = 'square'
    SCALE = 'scale'
    SINE = 'sine'
    # BFS-075: Ramp/Ramp.H:32-48 -- 0 -> 1 from `start` over `duration`
    LINEAR_RAMP = 'linearRamp'
    QUADRATIC_RAMP = 'quadraticRamp'
    HALF_COSINE_RAMP = 'halfCosineRamp'
    QUARTER_COSINE_RAMP = 'quarterCosineRamp'
    QUARTER_SINE_RAMP = 'quarterSineRamp'
    EXPONENTIAL_SQR_RAMP = 'exponentialSqrRamp'
    REVERSE_RAMP = 'reverseRamp'
    # BFS-076
    POLYNOMIAL = 'polynomial'
    TABLE_FILE = 'tableFile'
    # BFS-077
    REPEAT = 'repeat'
    SHIFT = 'shift'
    ADD = 'add'
    NORMALISE = 'normalise'
    CODED = 'coded'
    # D1 (GAP-V03-87, -88): squarePulse/squarePulse.C:49-50 (start, duration);
    # UniformTable1/UniformTable1.C:40-42 (low, high, values >= 2);
    # NonUniformTable1/NonUniformTable1.C:43-56 (values ((x y) ...) >= 2, read by the
    # embedded TableReader, TableReader/TableReader/TableReaderNew.C:58-75).
    SQUARE_PULSE = 'squarePulse'
    UNIFORM_TABLE = 'uniformTable'
    NON_UNIFORM_TABLE = 'nonUniformTable'


RAMP_TYPES = (
    Function1Type.LINEAR_RAMP, Function1Type.QUADRATIC_RAMP, Function1Type.HALF_COSINE_RAMP,
    Function1Type.QUARTER_COSINE_RAMP, Function1Type.QUARTER_SINE_RAMP,
    Function1Type.EXPONENTIAL_SQR_RAMP,
)

# Names a reverseRamp's `ramp` entry may take (reverseRamp.C:49).
RAMP_NAMES = tuple(t.value for t in RAMP_TYPES)
# D1: the ramp shapes the flow-rate ramp offers (6d750ce1) and reverseRamp may wrap: the six
# Ramp types plus squarePulse (any dimensionless Function1 is a valid `ramp`, reverseRamp.C:49).
RAMP_SHAPE_NAMES = RAMP_NAMES + ('squarePulse',)

# D1: Table/Table.C:149-160 -- outOfBounds (tableBase.H:67-77, default clamp) and
# interpolationScheme (interpolationWeights: linear (default), step, spline).
TABLE_OUT_OF_BOUNDS = ('clamp', 'error', 'warn', 'zero', 'repeat')
TABLE_INTERPOLATION = ('linear', 'step', 'spline')

# Compound types and the names of the inner Function1 entries they carry.
CHILD_KEYS = {
    Function1Type.SCALE: ('scale',),
    Function1Type.REPEAT: ('value',),
    Function1Type.SHIFT: ('value',),
    Function1Type.NORMALISE: ('value',),
    Function1Type.ADD: ('value1', 'value2'),
}

# `table` option keys written when set (Table/Table.H:52-80, tableBase.C).
TABLE_FILE_OPTIONS = ('format', 'nHeaderLine', 'refColumn', 'columns', 'separator',
                      'mergeSeparators', 'outOfBounds', 'interpolationScheme')


# The child element names carried under a Function1 DB element, per type. The
# canonical DB layout is: <function1><type>..</type> plus the per-type children.
_PARAM_KEYS = {
    Function1Type.CONSTANT: ('constant',),
    Function1Type.SQUARE: ('amplitude', 'frequency', 'level', 'markSpace', 'start'),
    Function1Type.SCALE: ('start', 'duration', 'value'),
    Function1Type.SINE: ('amplitude', 'frequency', 'level', 'start'),
    Function1Type.REVERSE_RAMP: ('ramp', 'start', 'duration'),
    Function1Type.POLYNOMIAL: ('coeffs',),
    Function1Type.TABLE_FILE: ('file',) + TABLE_FILE_OPTIONS,
    Function1Type.REPEAT: ('period', 'frequency', 'start'),
    Function1Type.SHIFT: ('start',),
    Function1Type.NORMALISE: ('bounds',),
    Function1Type.CODED: ('name', 'codeInclude', 'code'),
}
for _t in RAMP_TYPES:
    _PARAM_KEYS[_t] = ('start', 'duration')
_PARAM_KEYS[Function1Type.SQUARE_PULSE] = ('start', 'duration')
_PARAM_KEYS[Function1Type.UNIFORM_TABLE] = ('low', 'high', 'values')
_PARAM_KEYS[Function1Type.NON_UNIFORM_TABLE] = ('values',)
# inline `table` options, stored inside its <table> element (D1)
TABLE_OPTION_KEYS = ('outOfBounds', 'interpolationScheme')

# D1: the types the hosted editor offers. `tableFile` waits for the case-file input (decision
# D2) and `coded` for decision D3; both stay readable and written for old projects.
HOSTED_TYPES = tuple(t for t in Function1Type if t not in (Function1Type.TABLE_FILE, Function1Type.CODED))


@dataclass
class Function1:
    type: Function1Type = Function1Type.CONSTANT
    # scalar params by name (strings, as stored in the DB)
    params: dict = field(default_factory=dict)
    # table rows as (t, v) pairs
    table: list = field(default_factory=list)
    # inner Function1s of a compound type, by entry name (CHILD_KEYS)
    children: dict = field(default_factory=dict)

    def toOpenFOAM(self):
        """Return the OpenFOAM value/dict for this Function1."""
        if self.type == Function1Type.SQUARE_PULSE:
            return {'type': 'squarePulse', 'start': self.params.get('start') or '0',
                    'duration': self.params.get('duration', '1')}

        if self.type == Function1Type.UNIFORM_TABLE:
            return {'type': 'uniformTable', 'low': self.params.get('low', '0'),
                    'high': self.params.get('high', '1'),
                    'values': str(self.params.get('values', '')).split()}

        if self.type == Function1Type.NON_UNIFORM_TABLE:
            return {'type': 'nonUniformTable', 'values': [[x, y] for (x, y) in self.table]}

        if self.type in RAMP_TYPES:
            return {
                'type': self.type.value,
                'start': self.params.get('start') or '0',
                'duration': self.params.get('duration', '1'),
            }

        if self.type == Function1Type.REVERSE_RAMP:
            return {
                'type': 'reverseRamp',
                'ramp': self.params.get('ramp', 'linearRamp'),
                'start': self.params.get('start') or '0',
                'duration': self.params.get('duration', '1'),
            }

        if self.type == Function1Type.POLYNOMIAL:
            return {'type': 'polynomial', 'coeffs': self.params.get('coeffs', '0').split()}

        if self.type == Function1Type.TABLE_FILE:
            f = str(self.params.get('file', '')).strip()
            if not (f.startswith('"') and f.endswith('"')):
                f = '"' + f + '"'
            data = {'type': 'table', 'file': f}
            for key in TABLE_FILE_OPTIONS:
                v = str(self.params.get(key, '')).strip()
                if v:
                    data[key] = v.split() if key == 'columns' else v
            return data

        if self.type in (Function1Type.REPEAT, Function1Type.SHIFT, Function1Type.ADD,
                         Function1Type.NORMALISE):
            data = {'type': self.type.value}
            if self.type == Function1Type.REPEAT:
                # period and frequency are alternatives (Repeat.H:42-44)
                if self.params.get('period'):
                    data['period'] = self.params['period']
                elif self.params.get('frequency'):
                    data['frequency'] = self.params['frequency']
                if self.params.get('start'):
                    data['start'] = self.params['start']
            elif self.type == Function1Type.SHIFT:
                data['start'] = self.params.get('start', '0')
            elif self.type == Function1Type.NORMALISE:
                data['bounds'] = self.params.get('bounds', '0 1').split()
            for key in CHILD_KEYS[self.type]:
                child = self.children.get(key)
                data[key] = child.toOpenFOAM() if child is not None else '0'
            return data

        if self.type == Function1Type.CODED:
            def _block(text):
                return '#{\n' + str(text).strip('\n') + '\n#}'
            data = {'type': 'coded', 'name': self.params.get('name', 'function1Coded')}
            if self.params.get('codeInclude'):
                data['codeInclude'] = _block(self.params['codeInclude'])
            data['code'] = _block(self.params.get('code', 'return 0;'))
            return data

        if self.type == Function1Type.CONSTANT:
            return self.params.get('constant', '0')

        if self.type == Function1Type.TABLE:
            options = {k: str(self.params[k]).strip() for k in TABLE_OPTION_KEYS
                       if str(self.params.get(k, '')).strip()}
            if options:
                # Table.C:149-163: the options sit beside the embedded `values`
                return dict({'type': 'table'}, **options,
                            values=[[t, v] for (t, v) in self.table])
            return ('table', [[t, v] for (t, v) in self.table])

        if self.type == Function1Type.SQUARE:
            data = {
                'type': 'square',
                'amplitude': self.params.get('amplitude', '1'),
                'frequency': self.params.get('frequency', '1'),
                'level': self.params.get('level', '0'),
                'markSpace': self.params.get('markSpace', '1'),
            }
            if self.params.get('start'):
                data['start'] = self.params['start']
            return data

        if self.type == Function1Type.SCALE:
            ramp = self.children.get('scale')
            if ramp is not None:
                # `scale { type <ramp>; ... }` -- Ramp.H:50-66
                return {'type': 'scale', 'scale': ramp.toOpenFOAM(),
                        'value': self.params.get('value', '0')}
            return {
                'type': 'scale',
                'scale': 'squarePulse',
                'start': self.params.get('start', '0'),
                'duration': self.params.get('duration', '0'),
                'value': self.params.get('value', '0'),
            }

        if self.type == Function1Type.SINE:
            data = {
                'type': 'sine',
                'amplitude': self.params.get('amplitude', '1'),
                'frequency': self.params.get('frequency', '1'),
                'level': self.params.get('level', '0'),
            }
            if self.params.get('start'):
                data['start'] = self.params['start']
            return data

        raise ValueError(f'unknown Function1 type: {self.type}')

    def validate(self, label='Value', standardUnits=True):
        """Raise ValueError naming ``label`` when OpenFOAM 13 would refuse this Function1 (D1).
        ``standardUnits`` False: the host reads it in non-standard units (RV-BC-3)."""
        _validate(self, label)
        assertUnitConversions(self, label, standardUnits)

    # ── DB round-trip ───────────────────────────────────────────────────────
    def toDB(self, db, xpath):
        """Persist under ``xpath`` (see the DB persistence block at the end of the module)."""
        return _toDB(self, db, xpath)

    @classmethod
    def fromDB(cls, db, xpath):
        """Read a Function1 from the canonical DB layout rooted at ``xpath``.

        Layout: ``<xpath>/type``; ``constant`` as ``<xpath>/constant``; other
        scalar params under ``<xpath>/<type>/<key>``; table rows as
        ``<xpath>/table/row`` with ``t``/``v`` children.
        """
        import foamflow.coredb.libdb as xml
        t = Function1Type(db.getValue(xpath + '/type'))
        params = {}
        for key in _PARAM_KEYS.get(t, ()):
            p = xpath + '/constant' if key == 'constant' else f'{xpath}/{t.value}/{key}'
            if db.exists(p):
                params[key] = db.getValue(p)
        table = []
        if t == Function1Type.TABLE:
            for row in db.getElements(xpath + '/table/row'):
                table.append((xml.getText(row, 't'), xml.getText(row, 'v')))
            for key in TABLE_OPTION_KEYS:
                if db.exists(f'{xpath}/table/{key}'):
                    params[key] = db.getValue(f'{xpath}/table/{key}')
        if t == Function1Type.NON_UNIFORM_TABLE:
            flat = str(params.pop('values', '')).split()
            table = list(zip(flat[0::2], flat[1::2]))
        children = {}
        for key in CHILD_KEYS.get(t, ()):
            cpath = f'{xpath}/{t.value}/{key}'
            if db.exists(cpath + '/type'):
                children[key] = cls.fromDB(db, cpath)
        return cls(type=t, params=params, table=table, children=children)


# ── Validation (D1) ─────────────────────────────────────────────────────────
# The checks OpenFOAM 13 makes when it constructs each type; a host calls validate() before
# it saves, so a Function1 the solver would refuse is never written.

def _num(text, what):
    try:
        return float(str(text).strip())
    except (TypeError, ValueError):
        raise ValueError(f'{what}: a number is needed (got {text!r}).') from None


def _validate(f, label):
    t, p = f.type, f.params
    name = f'{label} ({t.value})'

    def need(key, what):
        if not str(p.get(key, '')).strip():
            raise ValueError(f'{name}: {what} is required.')
        return _num(p[key], f'{name} {what}')

    if t == Function1Type.CONSTANT:
        need('constant', 'the value')
    elif t in RAMP_TYPES or t in (Function1Type.SQUARE_PULSE, Function1Type.REVERSE_RAMP):
        # Ramp.C:39-40, squarePulse.C:49-50: duration required; Ramp.H:126 divides by it
        if str(p.get('start', '')).strip():
            _num(p['start'], f'{name} start')
        if need('duration', 'the duration') <= 0:
            raise ValueError(f'{name}: the duration must be greater than 0.')
        if t == Function1Type.REVERSE_RAMP and p.get('ramp', 'linearRamp') not in RAMP_SHAPE_NAMES:
            raise ValueError(f'{name}: unknown ramp {p.get("ramp")!r}.')
    elif t in (Function1Type.TABLE, Function1Type.NON_UNIFORM_TABLE):
        # Table.C:56-80 (not empty, strictly increasing); NonUniformTable1.C:58-64 (>= 2 rows)
        least = 2 if t == Function1Type.NON_UNIFORM_TABLE else 1
        if len(f.table) < least:
            raise ValueError(f'{name}: at least {least} row{"s" if least > 1 else ""} needed.')
        xs = [_num(x, f'{name} row {i + 1}') for i, (x, _) in enumerate(f.table)]
        for i, (_, y) in enumerate(f.table):
            _num(y, f'{name} row {i + 1}')
        if any(b <= a for a, b in zip(xs, xs[1:])):
            raise ValueError(f'{name}: the first column must strictly increase.')
        if t == Function1Type.TABLE:
            oob = str(p.get('outOfBounds', '')).strip()
            if oob and oob not in TABLE_OUT_OF_BOUNDS:
                raise ValueError(f'{name}: outOfBounds must be one of {", ".join(TABLE_OUT_OF_BOUNDS)}.')
            scheme = str(p.get('interpolationScheme', '')).strip()
            if scheme and scheme not in TABLE_INTERPOLATION:
                raise ValueError(f'{name}: interpolationScheme must be one of {", ".join(TABLE_INTERPOLATION)}.')
    elif t == Function1Type.UNIFORM_TABLE:
        # UniformTable1.C:40-53: low, high, at least 2 values
        if need('high', 'high') <= need('low', 'low'):
            raise ValueError(f'{name}: high must be greater than low.')
        values = str(p.get('values', '')).split()
        if len(values) < 2:
            raise ValueError(f'{name}: at least 2 values needed.')
        for v in values:
            _num(v, f'{name} value')
    elif t in (Function1Type.SQUARE, Function1Type.SINE):
        need('frequency', 'the frequency')   # Square.C:40, Sine.C:41
    elif t == Function1Type.POLYNOMIAL:
        coeffs = str(p.get('coeffs', '')).split()
        if not coeffs:   # Polynomial1.C:86-91
            raise ValueError(f'{name}: at least one coefficient is needed.')
        for c in coeffs:
            _num(c, f'{name} coefficient')
    elif t == Function1Type.REPEAT:
        # Repeat.C:37-48: exactly one of period and frequency
        has = [k for k in ('period', 'frequency') if str(p.get(k, '')).strip()]
        if len(has) != 1:
            raise ValueError(f'{name}: give the period or the frequency (one of them).')
        if need(has[0], 'the ' + has[0]) <= 0:
            raise ValueError(f'{name}: the {has[0]} must be greater than 0.')
    elif t == Function1Type.SHIFT:
        need('start', 'the start')            # Shift.C:39
    elif t == Function1Type.NORMALISE:
        bounds = str(p.get('bounds', '')).split()   # normalise.C:49, Pair<scalar>
        if len(bounds) != 2:
            raise ValueError(f'{name}: bounds are two numbers (low high).')
        if _num(bounds[1], name) <= _num(bounds[0], name):
            raise ValueError(f'{name}: the upper bound must be greater than the lower.')
    for key in CHILD_KEYS.get(t, ()):
        child = f.children.get(key)
        if child is None:
            if t == Function1Type.SCALE:
                continue   # the squarePulse shorthand carries no child
            raise ValueError(f'{name}: {key} is required.')
        child.validate(f'{label} {key}')


# ── DB persistence (R2-fix5 GBCS, BFS-075/076/077) ──────────────────────────
# Layout (the one fromDB reads, XSD group `function1ExtGroup`): `<xpath>/type`,
# `<xpath>/constant`, and for every other type a `<xpath>/<type>/` element whose
# leaves are the scalar params (_PARAM_KEYS) and whose inner Function1s sit
# under their CHILD_KEYS name, each a full Function1 layout again.

# types persisted through their own element, in the order the XSD group lists them
EXT_TYPES = tuple(t for t in Function1Type if t not in (Function1Type.CONSTANT, Function1Type.TABLE))


def _esc(text):
    from xml.sax.saxutils import escape
    return escape(str(text))


def _inner_xml(f):
    """The children of a Function1 element (type, constant/table, per-type element)."""
    out = [f'<type>{f.type.value}</type>']
    if f.type == Function1Type.CONSTANT:
        out.append(f"<constant>{_esc(f.params.get('constant', '0'))}</constant>")
    elif f.type == Function1Type.TABLE:
        out.append(f'<table>{_table_body(f)}</table>')
    else:
        body = []
        if f.type == Function1Type.NON_UNIFORM_TABLE:
            f = Function1(type=f.type, params={'values': ' '.join(f'{x} {y}' for x, y in f.table)})
        for key in _PARAM_KEYS.get(f.type, ()):
            v = f.params.get(key)
            if v is not None and str(v) != '' and key not in CHILD_KEYS.get(f.type, ()):
                body.append(f'<{key}>{_esc(v)}</{key}>')
        for key in CHILD_KEYS.get(f.type, ()):
            child = f.children.get(key)
            if child is not None:
                body.append(f'<{key}>{_inner_xml(child)}</{key}>')
        out.append(f'<{f.type.value}>{"".join(body)}</{f.type.value}>')
    return ''.join(out)


def _table_body(f):
    """The rows of an inline table, then its options (D1: Table.C:149-160)."""
    rows = ''.join(f'<row><t>{_esc(t)}</t><v>{_esc(v)}</v></row>' for t, v in f.table)
    for key in TABLE_OPTION_KEYS:
        v = str(f.params.get(key, '')).strip()
        if v:
            rows += f'<{key}>{_esc(v)}</{key}>'
    return rows


def _toDB(self, db, xpath):
    """Write this Function1 under ``xpath`` (an element of function1ScalarType).

    ``db`` must be inside a ``with CoreDB()`` transaction. A previous choice's
    per-type element is removed, so switching type leaves no stale coefficients.
    """
    ns = ' xmlns="https://foamflow.org"'
    for t in EXT_TYPES:
        if db.exists(f'{xpath}/{t.value}'):
            db.removeElement(f'{xpath}/{t.value}')
    db.setValue(xpath + '/type', self.type.value)
    if self.type == Function1Type.CONSTANT:
        db.setValue(xpath + '/constant', str(self.params.get('constant', '0')))
    elif self.type == Function1Type.TABLE:
        if db.exists(xpath + '/table'):
            db.removeElement(xpath + '/table')
        db.addElementFromString(xpath, f'<table{ns}>{_table_body(self)}</table>')
    else:
        inner = _inner_xml(self)
        element = inner[inner.index(f'<{self.type.value}>'):]
        element = element.replace(f'<{self.type.value}>', f'<{self.type.value}{ns}>', 1)
        db.addElementFromString(xpath, element)


# ── Host helpers (D1): one optional Function1 element per hosted value ──────
# A host stores a value that may vary as an OPTIONAL element of XSD type function1ScalarType.
# Absent = the host's old plain value, so an old project opens and writes as before.

def storeFunction1(db, parent, leaf, f):
    """Write ``f`` as ``<parent>/<leaf>``; ``f`` None removes the element. Inside ``with CoreDB()``."""
    xpath = f'{parent}/{leaf}'
    if f is None:
        if db.exists(xpath):
            db.removeElement(xpath)
        return
    if not db.exists(xpath):
        db.addElementFromString(parent, f'<{leaf} xmlns="https://foamflow.org">'
                                        f'<type>constant</type><constant>0</constant></{leaf}>')
    f.toDB(db, xpath)


def loadFunction1(db, xpath):
    """The Function1 stored at ``xpath``, or None when the optional element is absent."""
    if not db.exists(xpath + '/type'):
        return None
    return Function1.fromDB(db, xpath)


def function1Entry(db, xpath):
    """The writer helper: the dictionary value of the Function1 at ``xpath``, or None if absent."""
    f = loadFunction1(db, xpath)
    return None if f is None else f.toOpenFOAM()


# ── Unit conversions (RV-BC-3) ──────────────────────────────────────────────
# A host reads its Function1 in units that may be non-standard (a multiplier other than 1,
# unitConversion/unitConversionI.H:49-52), e.g. the swirl speed rpm in [rot/min]
# (omega1/omega1.C:54-60). Function1UnitConversions.C:99-112 assertNoConvertUnits aborts then; it
# is called by these types only (UniformTable1.C:44, NonUniformTable1.C:45), so a host with
# non-standard units must not offer them wherever its units reach.
NO_UNIT_CONVERSION_TYPES = (Function1Type.UNIFORM_TABLE, Function1Type.NON_UNIFORM_TABLE)

# The host property: every stored Function1 host whose value is read in non-standard units, by its
# path below the boundary condition element, with the subject a refusal names. A host not listed
# reads standard units (SI dimensions). The dialog asks hostStandardUnits(); case generation refuses
# a stored type of NO_UNIT_CONVERSION_TYPES here (setup_api/rules.py).
NON_STANDARD_UNIT_HOSTS = {
    # omega1.C:54-60: rpm read with units()["rpm"], [rot/min] (etc/controlDict)
    'flowRateInlet/flowRate/swirlCoeffs/rpmFunction1': 'Swirl speed [rpm]',
}


def hostStandardUnits(path):
    return path not in NON_STANDARD_UNIT_HOSTS


def childStandardUnits(t, standardUnits):
    """Whether the inner Function1s of a type ``t`` read standard units, given its own units.
    Repeat.C:69, Shift.C:40, Add.C:39-40 pass their units on; Scale.C:58,67 and normalise.C:50 give
    the inner function unitAny (standard), reverseRamp.C:49 dimless."""
    if t in (Function1Type.REPEAT, Function1Type.SHIFT, Function1Type.ADD):
        return standardUnits
    return True


def typesForUnits(types, standardUnits):
    """``types`` without the ones that refuse a unit conversion, when the units are non-standard."""
    if standardUnits:
        return tuple(types)
    return tuple(t for t in types if t not in NO_UNIT_CONVERSION_TYPES)


def unitConversionRefusal(f, label='Value', standardUnits=True):
    """The message naming the first nested type that refuses a unit conversion, or None."""
    if not standardUnits and f.type in NO_UNIT_CONVERSION_TYPES:
        return (f'{label} ({f.type.value}): it is read with a unit conversion here, which '
                f'{f.type.value} does not support. Choose another type.')
    inner = childStandardUnits(f.type, standardUnits)
    for key in CHILD_KEYS.get(f.type, ()):
        child = f.children.get(key)
        if child is not None:
            why = unitConversionRefusal(child, f'{label} {key}', inner)
            if why:
                return why
    return None


def assertUnitConversions(f, label='Value', standardUnits=True):
    why = unitConversionRefusal(f, label, standardUnits)
    if why:
        raise ValueError(why)

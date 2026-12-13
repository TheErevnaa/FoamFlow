#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""OpenFOAM 13 Function2 model + serialiser (decision D1, step 4).

A Function2 is a scalar function of two arguments x and y (for a swirl inlet: time and radius,
swirlInletVelocityFvPatchVectorField.C:62-84). The types are those OpenFOAM 13 registers in
src/OpenFOAM/primitives/functions/Function2 (coded waits for decision D3):

  * ``constant``     Constant/Constant2.C:78 ``value``          -> a bare value
  * ``zero``, ``one``  Zero/ZeroConstant2.H, One/OneConstant2.H -> ``{type zero;}``
  * ``function1``    Function1/Function12.C:43-71: a Function1 of x (``value1``) or of y
                     (``value2``), exactly one of them
  * ``product``      Product/Product2.C:45-118: ``value1`` (Function1 of x) times ``value2``
                     (Function1 of y); scalar, so no ``<type>`` suffix (Product2.H:50-52)
  * ``radial``       Radial/Radial2.C:41: ``value``, a Function1 of sqrt(x^2 + y^2)
  * ``scale``        Scale/Scale2.C:39-58: ``scale`` (Function2) times ``value`` (Function2);
                     the optional xScale / yScale are not offered
  * ``uniformTable`` UniformTable2/UniformTable2.C:39-41: ``low (x y)``, ``high (x y)``,
                     ``values m n ((..) ..)`` (a RectangularMatrix, Matrix/MatrixIO.C:84-142;
                     rows run along x, columns along y; it refuses unit conversions)

Host API (the same shape as foamflow.base.function1):
  ``storeFunction2(db, parent, leaf, f)`` writes an optional element of XSD type
  ``function2ScalarType`` (None removes it); ``loadFunction2(db, xpath)`` reads it (None when
  absent); ``function2Entry(db, xpath)`` is the writer helper (the keyword's value or None);
  ``f.validate(label)`` raises ValueError before a host saves. Edit with
  ``foamflow.view.widgets.function1_editor.Function2Editor``.
"""

from dataclasses import dataclass, field
from enum import Enum

from foamflow.base.function1 import Function1, _inner_xml as _f1_inner_xml, _esc, _num


class Function2Type(Enum):
    CONSTANT = 'constant'
    ZERO = 'zero'
    ONE = 'one'
    FUNCTION1 = 'function1'
    PRODUCT = 'product'
    RADIAL = 'radial'
    SCALE = 'scale'
    UNIFORM_TABLE = 'uniformTable'


# the entries a type holds: Function1 children, Function2 children
F1_CHILDREN = {
    Function2Type.FUNCTION1: ('value',),
    Function2Type.PRODUCT: ('value1', 'value2'),
    Function2Type.RADIAL: ('value',),
}
F2_CHILDREN = {Function2Type.SCALE: ('scale', 'value')}
# per-type elements of function2ScalarType (zero / one carry none)
_ELEMENT_TYPES = (Function2Type.FUNCTION1, Function2Type.PRODUCT, Function2Type.RADIAL,
                  Function2Type.SCALE, Function2Type.UNIFORM_TABLE)


@dataclass
class Function2:
    type: Function2Type = Function2Type.CONSTANT
    # scalar params: constant; function1 'argument' ('x' | 'y'); uniformTable 'low' / 'high' ('x y')
    params: dict = field(default_factory=dict)
    # uniformTable rows (one tuple per x value, one entry per y value)
    table: list = field(default_factory=list)
    # Function1 / Function2 children by entry name (F1_CHILDREN / F2_CHILDREN)
    children: dict = field(default_factory=dict)

    def toOpenFOAM(self):
        t = self.type
        if t == Function2Type.CONSTANT:
            return str(self.params.get('constant', '0'))
        if t in (Function2Type.ZERO, Function2Type.ONE):
            return {'type': t.value}
        if t == Function2Type.FUNCTION1:
            key = 'value2' if self.params.get('argument') == 'y' else 'value1'
            return {'type': 'function1', key: self._f1('value')}
        if t == Function2Type.PRODUCT:
            return {'type': 'product', 'value1': self._f1('value1'), 'value2': self._f1('value2')}
        if t == Function2Type.RADIAL:
            return {'type': 'radial', 'value': self._f1('value')}
        if t == Function2Type.SCALE:
            return {'type': 'scale',
                    'scale': self._f2('scale'), 'value': self._f2('value')}
        if t == Function2Type.UNIFORM_TABLE:
            rows = [list(r) for r in self.table]
            m, n = len(rows), (len(rows[0]) if rows else 0)
            matrix = f'{m} {n} (' + ' '.join('(' + ' '.join(r) + ')' for r in rows) + ')'
            return {'type': 'uniformTable', 'low': str(self.params.get('low', '0 0')).split(),
                    'high': str(self.params.get('high', '1 1')).split(), 'values': matrix}
        raise ValueError(f'unknown Function2 type: {t}')

    def _f1(self, key):
        child = self.children.get(key)
        return child.toOpenFOAM() if child is not None else '0'

    def _f2(self, key):
        child = self.children.get(key)
        return child.toOpenFOAM() if child is not None else '0'

    def validate(self, label='Value'):
        """Raise ValueError naming ``label`` when OpenFOAM 13 would refuse this Function2."""
        t, p = self.type, self.params
        name = f'{label} ({t.value})'
        if t == Function2Type.CONSTANT:
            if not str(p.get('constant', '')).strip():
                raise ValueError(f'{name}: the value is required.')
            _num(p['constant'], name)
        elif t == Function2Type.UNIFORM_TABLE:
            pairs = {}
            for key in ('low', 'high'):
                parts = str(p.get(key, '')).split()
                if len(parts) != 2:
                    raise ValueError(f'{name}: {key} is two numbers (x y).')
                pairs[key] = [_num(v, f'{name} {key}') for v in parts]
            if any(h <= lo for lo, h in zip(pairs['low'], pairs['high'])):
                raise ValueError(f'{name}: high must be greater than low in x and in y.')
            # UniformTable2.C:43-60 derives the steps from (m - 1) and (n - 1)
            if len(self.table) < 2 or any(len(r) != len(self.table[0]) for r in self.table) \
                    or len(self.table[0]) < 2:
                raise ValueError(f'{name}: the table needs at least 2 rows and 2 columns, every row full.')
            for r in self.table:
                for v in r:
                    _num(v, f'{name} value')
        for key in F1_CHILDREN.get(t, ()):
            child = self.children.get(key)
            if child is None:
                raise ValueError(f'{name}: {key} is required.')
            child.validate(f'{label} {key}')
        for key in F2_CHILDREN.get(t, ()):
            child = self.children.get(key)
            if child is None:
                raise ValueError(f'{name}: {key} is required.')
            child.validate(f'{label} {key}')

    # ── DB round-trip (XSD function2ScalarType) ─────────────────────────────
    def toDB(self, db, xpath):
        """Write under ``xpath`` (an existing function2ScalarType element), inside ``with CoreDB()``."""
        ns = ' xmlns="https://foamflow.org"'
        for name in ('constant',) + tuple(t.value for t in _ELEMENT_TYPES):
            if db.exists(f'{xpath}/{name}'):
                db.removeElement(f'{xpath}/{name}')
        db.setValue(xpath + '/type', self.type.value)
        if self.type == Function2Type.CONSTANT:
            db.addElementFromString(xpath, f"<constant{ns}>{_esc(self.params.get('constant', '0'))}</constant>")
        elif self.type in _ELEMENT_TYPES:
            body = _type_body(self)
            db.addElementFromString(xpath, f'<{self.type.value}{ns}>{body}</{self.type.value}>')

    @classmethod
    def fromDB(cls, db, xpath):
        t = Function2Type(db.getValue(xpath + '/type'))
        params, table, children = {}, [], {}
        base = f'{xpath}/{t.value}'
        if t == Function2Type.CONSTANT and db.exists(xpath + '/constant'):
            params['constant'] = db.getValue(xpath + '/constant')
        for key in ('argument', 'low', 'high'):
            if db.exists(f'{base}/{key}'):
                params[key] = db.getValue(f'{base}/{key}')
        if t == Function2Type.UNIFORM_TABLE and db.exists(base + '/values'):
            table = [tuple(r.split()) for r in str(db.getValue(base + '/values')).split(';') if r.strip()]
        for key in F1_CHILDREN.get(t, ()):
            if db.exists(f'{base}/{key}/type'):
                children[key] = Function1.fromDB(db, f'{base}/{key}')
        for key in F2_CHILDREN.get(t, ()):
            if db.exists(f'{base}/{key}/type'):
                children[key] = cls.fromDB(db, f'{base}/{key}')
        return cls(type=t, params=params, table=table, children=children)


def _inner_xml(f):
    """The children of a function2ScalarType element (for a nested Function2)."""
    out = f'<type>{f.type.value}</type>'
    if f.type == Function2Type.CONSTANT:
        out += f"<constant>{_esc(f.params.get('constant', '0'))}</constant>"
    elif f.type in _ELEMENT_TYPES:
        out += f'<{f.type.value}>{_type_body(f)}</{f.type.value}>'
    return out


def _type_body(f):
    body = ''
    if f.type == Function2Type.FUNCTION1:
        body += f"<argument>{'y' if f.params.get('argument') == 'y' else 'x'}</argument>"
    if f.type == Function2Type.UNIFORM_TABLE:
        for key in ('low', 'high'):
            body += f"<{key}>{_esc(' '.join(str(f.params.get(key, '')).split()))}</{key}>"
        body += '<values>' + _esc('; '.join(' '.join(r) for r in f.table)) + '</values>'
    for key in F1_CHILDREN.get(f.type, ()):
        child = f.children.get(key)
        if child is not None:
            body += f'<{key}>{_f1_inner_xml(child)}</{key}>'
    for key in F2_CHILDREN.get(f.type, ()):
        child = f.children.get(key)
        if child is not None:
            body += f'<{key}>{_inner_xml(child)}</{key}>'
    return body


# ── Host helpers ─────────────────────────────────────────────────────────────
def storeFunction2(db, parent, leaf, f):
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


def loadFunction2(db, xpath):
    if not db.exists(xpath + '/type'):
        return None
    return Function2.fromDB(db, xpath)


def function2Entry(db, xpath):
    f = loadFunction2(db, xpath)
    return None if f is None else f.toOpenFOAM()

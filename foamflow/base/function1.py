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

Keeping this in one place means a future ``Function1Editor`` widget and every
writer agree on the DB layout and the emitted dictionary.
"""

from dataclasses import dataclass, field
from enum import Enum


class Function1Type(Enum):
    CONSTANT = 'constant'
    TABLE = 'table'
    SQUARE = 'square'
    SCALE = 'scale'
    SINE = 'sine'


# The child element names carried under a Function1 DB element, per type. The
# canonical DB layout is: <function1><type>..</type> plus the per-type children.
_PARAM_KEYS = {
    Function1Type.CONSTANT: ('constant',),
    Function1Type.SQUARE: ('amplitude', 'frequency', 'level', 'markSpace', 'start'),
    Function1Type.SCALE: ('start', 'duration', 'value'),
    Function1Type.SINE: ('amplitude', 'frequency', 'level', 'start'),
}


@dataclass
class Function1:
    type: Function1Type = Function1Type.CONSTANT
    # scalar params by name (strings, as stored in the DB)
    params: dict = field(default_factory=dict)
    # table rows as (t, v) pairs
    table: list = field(default_factory=list)

    def toOpenFOAM(self):
        """Return the OpenFOAM value/dict for this Function1."""
        if self.type == Function1Type.CONSTANT:
            return self.params.get('constant', '0')

        if self.type == Function1Type.TABLE:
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

    # ── DB round-trip ───────────────────────────────────────────────────────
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
        return cls(type=t, params=params, table=table)

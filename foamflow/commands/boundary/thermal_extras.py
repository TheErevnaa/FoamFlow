# -*- coding: utf-8 -*-
"""The optional ``<boundary>/thermalExtras`` group (thermal_extras_widget.py):
the rule its hosts save through (the free stream dialog's supersonic switch,
the wall and thermally coupled wall dialogs' extras).

``steps(db, bxpath, values)`` with ``values`` = {leaf: text} in the form's
order: a non-default value is written, an existing leaf is always updated,
an empty text value of an existing leaf removes it (the writer then omits
it); the group element is created with its first leaf.
"""
from __future__ import annotations

from xml.sax.saxutils import escape

from . import _bsteps

NS = 'https://foamflow.org'

# leaf -> default (text leaves); the check leaves default 'false'
TEXT = (
    ('externalRelaxation', '1'), ('heatFluxRampStart', '0'), ('heatFluxRampDuration', '0'),
    ('heatPower', ''), ('externalQr', ''), ('externalQrRelaxation', '1'),
    ('coupledQs', ''), ('coupledQ', ''),
    ('membraneNeighbourPatch', ''), ('membraneC', '1'), ('membraneProperty', 'massFraction'),
)
CHECK = ('multiphaseTemperature', 'solidRadiationEmissivity', 'freestreamSupersonic', 'membraneEnabled')
_DEFAULT = dict(TEXT)


def default_of(leaf: str) -> str:
    return _DEFAULT.get(leaf, 'false')


def steps(db, bxpath: str, values: dict) -> list:
    base = bxpath + '/thermalExtras'
    base_exists = db.exists(base)
    out = []
    for leaf, val in values.items():
        p = base + '/' + leaf
        if db.exists(p):
            if val == '' and leaf in _DEFAULT:
                out.append(_bsteps.remove(p))
            else:
                out.append(_bsteps.setNoted(p, val, leaf, None))
        elif val not in (default_of(leaf), ''):
            if not base_exists:
                out.append(_bsteps.add(bxpath, f'<thermalExtras xmlns="{NS}"></thermalExtras>', 'thermal_extras'))
                base_exists = True
            out.append(_bsteps.add(base, f'<{leaf} xmlns="{NS}">{escape(val)}</{leaf}>', leaf))
    return out


def read(db, bxpath: str, leaves) -> dict:
    base = bxpath + '/thermalExtras/'
    out = {}
    for leaf in leaves:
        if leaf in _DEFAULT:
            out[leaf] = db.getValue(base + leaf) if db.exists(base + leaf) else _DEFAULT[leaf]
        else:
            out[leaf] = db.exists(base + leaf) and db.getValue(base + leaf) == 'true'
    return out


__all__ = ['TEXT', 'CHECK', 'default_of', 'steps', 'read']

# -*- coding: utf-8 -*-
"""The v13 run-time function objects of a point surface and a cell-region surface (GW.7 r3).

A point surface is sampled by ``probes`` (src/sampling/probes/probes.C:296-317: ``probeLocations``
and ``fields`` required; ``fixedLocations`` true and ``interpolationScheme`` cell by default;
etc/caseDicts/functions/probes/probes.cfg: libs ("libsampling.so")).

A region surface is reduced by ``volFieldValue`` over its cells
(src/functionObjects/field/fieldValues/volFieldValue/volFieldValue.C:54-67 operations, :207
``operation`` required; fieldValue.C:90-91 ``fields`` and ``writeFields`` required;
etc/caseDicts/functions/volFieldValue/volValue.cfg: libs ("libfieldFunctionObjects.so"),
writeFields false). The cells are its ``cellZone`` (generatedCellZone.C:96-117): a named zone, or a
zone generator: ``set`` (zoneGenerators/set/set.H) or ``box`` (zoneGenerators/volume/box/box.H,
``min``/``max``). A cell-value expression has no zone generator in v13, so that method is refused
with the reason.
"""
from __future__ import annotations

#: the library of each type: the caller that stores the entry names it, the controlDict writer loads it case-wide
LIBRARIES = {'probes': '"libsampling.so"', 'volFieldValue': '"libfieldFunctionObjects.so"'}

#: volFieldValue::operationTypeNames_ (volFieldValue.C:54-67), in v13 order; no default (lookup).
VOL_OPERATIONS = ('none', 'sum', 'sumMag', 'average', 'volAverage', 'volIntegrate',
                  'min', 'max', 'minMag', 'maxMag', 'CoV', 'UI')

EXPRESSION_REFUSAL = ('A region chosen by a cell-value expression has no v13 cell zone to reduce '
                      'during the run (volFieldValue takes a cell zone, a cell set or a box); '
                      'choose the cells by a cell zone, a cell set or a box to write it.')


class PointRegionRefusal(ValueError):
    """The point / region surface cannot be written as a v13 function object; the text says why."""


def _num(text) -> float:
    try:
        return float(str(text).strip())
    except ValueError:
        raise PointRegionRefusal(f'{text!r} is not a number.') from None


def probesFunction(point, fields, interpolate: bool = False) -> dict:
    """The ``probes`` function object at one point ``[x, y, z]``."""
    fo = {'type': 'probes', 'writeControl': 'writeTime',
          'fields': list(fields), 'probeLocations': [[_num(v) for v in point]]}
    if interpolate:
        fo['interpolationScheme'] = 'cellPoint'
    return fo


def regionCellZone(scaffold):
    """The volFieldValue ``cellZone`` entry of a RegionScaffold: a zone name or a generator dict."""
    method = scaffold.method
    if method == 'czone':
        name = (scaffold.zoneName or '').strip()
        if not name:
            raise PointRegionRefusal('Enter the cell zone name.')
        return name
    if method == 'set':
        name = (scaffold.setName or '').strip()
        if not name:
            raise PointRegionRefusal('Enter the cell set name.')
        return {'type': 'set', 'zoneType': 'cell', 'setName': name}
    if method == 'box':
        lo = [_num(getattr(scaffold, 'boxMin' + a)) for a in 'XYZ']
        hi = [_num(getattr(scaffold, 'boxMax' + a)) for a in 'XYZ']
        return {'type': 'box', 'zoneType': 'cell', 'min': lo, 'max': hi}
    if method == 'expr':
        raise PointRegionRefusal(EXPRESSION_REFUSAL)
    raise PointRegionRefusal(f'Unknown region method "{method}".')


def volFieldValueFunction(scaffold, fields) -> dict:
    """The ``volFieldValue`` function object over the region's cells; ``operation`` comes from the
    options (applySurfaceOptions), v13 has no default for it."""
    return {'type': 'volFieldValue', 'writeControl': 'writeTime',
            'writeFields': 'false', 'fields': list(fields), 'cellZone': regionCellZone(scaffold)}


def pointRegionFunctions(scaffold, key: str, fields, interpolate: bool = False):
    """``{name: dict}`` for a PointScaffold / RegionScaffold, or None for any other scaffold."""
    from foamflow.base.scaffold.point_scaffold import PointScaffold
    from foamflow.base.scaffold.region_scaffold import RegionScaffold
    if isinstance(scaffold, PointScaffold):
        return {f'{key}_probes': probesFunction((scaffold.pointX, scaffold.pointY, scaffold.pointZ),
                                                fields, interpolate)}
    if isinstance(scaffold, RegionScaffold):
        return {f'{key}_volFieldValue': volFieldValueFunction(scaffold, fields)}
    return None

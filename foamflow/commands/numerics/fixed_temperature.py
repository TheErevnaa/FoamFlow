# -*- coding: utf-8 -*-
"""Rules of the fixedTemperature sources table
(``solution/numerical_conditions/fixed_temperature_sources_widget.py``).

One row per system/fvConstraints ``fixedTemperature`` source: a name, a zone
(a named cell zone, or a sphere, box or cylinder zoneGenerator), a temperature
and no time window (v13 has none, FA-A23-2; fixedTemperature.C readCoeffs
reads ``mode`` and ``temperature``). The stored text is the YAML list
FvConstraints reads. Keys a row cannot show (mode lookup, T, phase) ride along
untouched (``extra``; the zone's own extra keys in ``zone_extra``).

A row is a plain dict of the table's cell texts::

    {'name', 'zone': 'Named zone' | 'Sphere' | 'Box' | 'Cylinder',
     'zone_text', 'radius', 'temperature', 'extra': {...}, 'zone_extra': {...}}
"""
from __future__ import annotations

NAMED, SPHERE, BOX, CYLINDER = 'Named zone', 'Sphere', 'Box', 'Cylinder'
ZONES = (NAMED, SPHERE, BOX, CYLINDER)
ZONE_KEYS = {'sphere': ('centre', 'radius'), 'box': ('box',),
             'cylinder': ('point1', 'point2', 'radius')}
_KIND = {'sphere': SPHERE, 'box': BOX, 'cylinder': CYLINDER}
SHOWN = ('name', 'region', 'cellZone', 'temperature', 'timeStart', 'duration')  # the last two are dropped on load


def num(text):
    """A cell's text as int or float when it reads as one, else the text."""
    text = (text or '').strip()
    try:
        return float(text) if any(c in text for c in '.eE') else int(text)
    except ValueError:
        return text


def row_from_entry(entry, index: int) -> dict:
    """One stored entry -> the row the table shows (``index`` is its row:
    the default name is ``source<index + 1>``)."""
    entry = dict(entry or {})
    extra = {k: v for k, v in entry.items() if k not in SHOWN}
    zone = entry.get('cellZone', 'all')
    gen = zone.get('type') if isinstance(zone, dict) else None
    row = {'name': str(entry.get('name', f'source{index + 1}')), 'zone': NAMED, 'zone_text': '', 'radius': '',
           'temperature': '' if entry.get('temperature') is None else str(entry['temperature']),
           'extra': extra, 'zone_extra': {}}
    if gen in ZONE_KEYS:
        row['zone'] = _KIND[gen]
        if gen == 'sphere':
            points = [zone.get('centre') or []]
        elif gen == 'box':
            points = list(zone.get('box') or [])
        else:
            points = [zone.get('point1') or [], zone.get('point2') or []]
        row['zone_text'] = ' '.join(str(c) for p in points for c in (p or []))
        row['radius'] = str(zone.get('radius', '')) if gen != 'box' else ''
        row['zone_extra'] = {k: v for k, v in zone.items() if k not in ('type', 'zoneType') + ZONE_KEYS[gen]}
    else:
        row['zone_text'] = str(zone)
    return row


def entry_from_row(row: dict, index: int) -> dict:
    """One table row -> the stored entry."""
    extra = dict(row.get('extra') or {})
    legacy = extra.pop('_zoneExtra', None) or {}          # the widget's own carrier of the zone's extra keys
    zone_extra = dict(row.get('zone_extra') or legacy)
    entry = {'name': (row.get('name') or '').strip() or f'source{index + 1}'}
    kind = row.get('zone') or NAMED
    numbers = [num(c) for c in (row.get('zone_text') or '').strip().replace(',', ' ').split()]
    radius = (row.get('radius') or '').strip()
    if kind == SPHERE:
        zone = {'type': 'sphere', 'zoneType': 'cell', 'centre': numbers, 'radius': num(radius)}
    elif kind == BOX:
        zone = {'type': 'box', 'zoneType': 'cell', 'box': [numbers[:3], numbers[3:6]]}
    elif kind == CYLINDER:
        zone = {'type': 'cylinder', 'zoneType': 'cell', 'point1': numbers[:3],
                'point2': numbers[3:6], 'radius': num(radius)}
    else:
        zone = None
    if zone is not None:
        zone.update(zone_extra)
        entry['cellZone'] = zone
    else:
        entry['cellZone'] = (row.get('zone_text') or '').strip() or 'all'
    temperature = (row.get('temperature') or '').strip()
    if temperature:
        entry['temperature'] = num(temperature)
    entry.update(extra)
    return entry


def rows_to_text(rows) -> str:
    """The table's rows -> the stored YAML text ('' for no row)."""
    import yaml
    entries = [entry_from_row(r, i) for i, r in enumerate(rows)]
    if not entries:
        return ''
    return yaml.safe_dump(entries, default_flow_style=None, sort_keys=False)


def text_to_rows(text) -> list:
    """The stored YAML text -> the table's rows (unreadable text or a
    non-list: no row; entries that are not mappings are skipped)."""
    import yaml
    try:
        entries = yaml.safe_load(text or '') or []
    except yaml.YAMLError:
        entries = []
    rows = []
    for entry in entries if isinstance(entries, list) else []:
        if isinstance(entry, dict):
            rows.append(row_from_entry(entry, len(rows)))
    return rows


# FF-0353 / FF-0354: a zone generator takes exactly its numbers (sphere: a centre of 3,
# box: min and max, 6; cylinder: point1 and point2, 6), each a number (or a $parameter),
# and the temperature is a number (or a $parameter): anything else is refused instead
# of being sliced or stored as text.
ZONE_COUNTS = {SPHERE: 3, BOX: 6, CYLINDER: 6}
_ZONE_WORDS = {SPHERE: 'a centre of 3 numbers', BOX: '6 numbers (min x y z, max x y z)',
               CYLINDER: '6 numbers (point1 x y z, point2 x y z)'}


def _is_number(value) -> bool:
    import math
    if isinstance(value, bool):
        return False
    if isinstance(value, (int, float)):
        return math.isfinite(value)
    text = str(value).strip()
    if text.startswith('$') and len(text) > 1:
        return True
    try:
        return math.isfinite(float(text))
    except ValueError:
        return False


def _source_refusal(name, kind, numbers, radius, temperature):
    """``(key, code, message)`` of one source, or None. ``temperature`` None: not
    given. ``radius`` is not checked here (not part of FF-0353)."""
    if kind in ZONE_COUNTS:
        if len(numbers) != ZONE_COUNTS[kind] or not all(_is_number(v) for v in numbers):
            return 'zone_text', 'bad_zone', f'{name}: {kind} zone needs {_ZONE_WORDS[kind]}'
    if temperature is not None and not _is_number(temperature):
        return 'temperature', 'not_a_number', f'{name}: the temperature must be a number'
    return None


def row_refusal(row: dict, index: int):
    """The first refusal of one table row: ``(key, code, message)`` or None."""
    kind = row.get('zone') or NAMED
    name = (row.get('name') or '').strip() or f'source{index + 1}'
    numbers = (row.get('zone_text') or '').strip().replace(',', ' ').split() if kind in ZONE_COUNTS else []
    temperature = (row.get('temperature') or '').strip()
    return _source_refusal(name, kind, numbers, row.get('radius') or '', temperature or None)


def text_refusal(text):
    """The first refusal of the stored YAML list: ``(index, key, code, message)`` or None.
    Unreadable text is left to the parse (no row), as before."""
    import yaml
    try:
        entries = yaml.safe_load(text or '') or []
    except yaml.YAMLError:
        return None
    for i, entry in enumerate(entries if isinstance(entries, list) else []):
        if not isinstance(entry, dict):
            continue
        name = str(entry.get('name', f'source{i + 1}'))
        zone = entry.get('cellZone')
        gen = zone.get('type') if isinstance(zone, dict) else None
        kind, numbers, radius = NAMED, [], None
        if gen in ZONE_KEYS:
            kind = _KIND[gen]
            points = ([zone.get('centre')] if gen == 'sphere' else
                      zone.get('box') if gen == 'box' else [zone.get('point1'), zone.get('point2')])
            points = points if isinstance(points, (list, tuple)) else [points]
            whole = len(points) == (1 if gen == 'sphere' else 2) and all(
                isinstance(p, (list, tuple)) and len(p) == 3 for p in points)
            numbers = [c for p in points for c in p] if whole else []      # [] fails the count
            radius = zone.get('radius', '')
        temperature = entry.get('temperature')
        if isinstance(temperature, (dict, list)):
            temperature = None      # a Function1 written by hand rides along (the table does not show it)
        bad =_source_refusal(name, kind, numbers, radius, temperature)
        if bad:
            return (i,) + bad
    return None


# FF-0353: the row's numbers are not sliced: a Box or Cylinder with more than six
# numbers keeps them all in its second point, so the save's check (text_refusal)
# refuses it instead of storing the first six.
_entry_from_row_sliced = entry_from_row


def entry_from_row(row: dict, index: int) -> dict:     # noqa: F811
    entry = _entry_from_row_sliced(row, index)
    kind = row.get('zone') or NAMED
    if kind in (BOX, CYLINDER):
        numbers = [num(c) for c in (row.get('zone_text') or '').strip().replace(',', ' ').split()]
        if len(numbers) > 6:
            zone = entry['cellZone']
            if kind == BOX:
                zone['box'] = [numbers[:3], numbers[3:]]
            else:
                zone['point2'] = numbers[3:]
    return entry


entry_from_row.__wrapped__ = _entry_from_row_sliced


# F4S3 s6: the case writer reads this text as a YAML list (fv_constraints.py); text
# that is not YAML, or not a list, is refused at the operation with the reason and
# what to enter (the writer skips it, so it never stops the case write).
_text_refusal_entries_only = text_refusal


def text_refusal(text):
    """The first refusal of the stored YAML list: ``(index, key, code, message)`` or
    None. Text that is not YAML, or not a list, is refused (index 0, key 'text')."""
    import yaml
    try:
        entries = yaml.safe_load(text or '')
    except yaml.YAMLError as exc:
        reason = (str(exc).strip().splitlines() or ['unreadable'])[0]
        return (0, 'text', 'invalid_yaml',
                f'the text is not valid YAML ({reason}); enter a YAML list of sources, one per table row')
    if entries is not None and not isinstance(entries, list):
        return (0, 'text', 'not_a_list',
                'the text is not a YAML list; enter a list of sources ("- name: ..."), one per table row')
    return _text_refusal_entries_only(text)


text_refusal.__wrapped__ = _text_refusal_entries_only


# GW.7 PF-41: a source acts in one region. v13 reads system/<region>/fvConstraints of that region only, so in a
# case with several regions every row names its region (a real one, no default); a single-region case has none.
def case_regions() -> list:
    """The regions a row chooses from; [] for a single-region case (or no open case)."""
    from foamflow.coredb import coredb
    try:
        regions = list(coredb.CoreDB().getRegions())
    except (LookupError, ValueError, TypeError, AttributeError, RuntimeError, AssertionError):  # AssertionError: no open case
        return []
    return regions if len(regions) > 1 else []


def region_refusal(entry: dict, index: int, regions: list):
    """``(code, message)`` when the stored entry names no region of a case with several, or None."""
    if not regions:
        return None
    name = str(entry.get('name') or f'source{index + 1}')
    region = str(entry.get('region') or '').strip()
    if not region:
        return 'missing', (f'{name}: choose the region. The case has several regions and the source acts in one '
                           f'({", ".join(regions)})')
    if region not in regions:
        return 'not_a_choice', f'{name}: the case has no region {region} (it has {", ".join(regions)})'
    return None


def text_region_refusal(text, regions=None):
    """The first region refusal of the stored YAML list: ``(index, 'region', code, message)`` or None."""
    import yaml
    try:
        entries = yaml.safe_load(text or '')
    except yaml.YAMLError:
        return None      # text_refusal says it
    regions = case_regions() if regions is None else regions
    for i, entry in enumerate(entries if isinstance(entries, list) else []):
        bad = region_refusal(entry, i, regions) if isinstance(entry, dict) else None
        if bad:
            return (i, 'region') + bad
    return None


_row_from_entry_without_region = row_from_entry
_entry_from_row_without_region = entry_from_row


def row_from_entry(entry, index: int) -> dict:     # noqa: F811
    row = _row_from_entry_without_region(entry, index)
    if (entry or {}).get('region'):
        row['region'] = str(entry['region'])
    return row


def entry_from_row(row: dict, index: int) -> dict:     # noqa: F811
    entry = _entry_from_row_without_region(row, index)
    region = str(row.get('region') or '').strip()
    return {'name': entry.pop('name'), 'region': region, **entry} if region else entry


row_from_entry.__wrapped__ = _row_from_entry_without_region
entry_from_row.__wrapped__ = _entry_from_row_without_region

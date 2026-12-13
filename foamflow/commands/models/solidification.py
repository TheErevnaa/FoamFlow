# -*- coding: utf-8 -*-
"""Solidification & Melting (work package S1-6 part B): the page
``foamflow/view/setup/models/phase_change/solidification_melting_page.py`` and
the dialog that hosts it (``solidification_melting_dialog.py``).

``models.solidification.get``   a region's dedicated entries, the promotion
                                offers of the Additional fvModels YAML list and
                                the promoted entries that can be undone, as the
                                project would hold them after the staged
                                Promote / Undo promotion steps (``pending``,
                                looked at in a transaction that is rolled back).
``models.solidification.save``  the dialog's OK, in one transaction: the staged
                                promotions first (the page's working copy was
                                taken from their result), then per region the
                                removals (a rename removes the old name) and the
                                changed or added entries.

An entry is a plain dict whose keys are the fields of
``foamflow.base.solidification.entry.SolidificationEntry`` (camelCase, as
stored): ``entry_dict`` / ``entry_from_dict``.
"""
from __future__ import annotations

import dataclasses

from ..errors import FieldError, ValidationFailed

NUMBER_KEYS = ('initialFraction', 'Tsol', 'Tliq', 'L', 'numericalMushyHalfWidth', 'Cu', 'q', 'relax', 'alpha1e',
               'CpRef', 'rhoRef', 'beta')
TEXT_KEYS = ('region', 'name', 'cellZoneScope', 'initialState', 'thermoMode', 'promotedFromYaml')
BOOL_KEYS = ('enabled', 'useBuoyancy', 'promotedFromAdditional')
INT_KEYS = ('promotedFromYamlIndex', 'schemaVersion')
NOT_NULL = ('numericalMushyHalfWidth',) + TEXT_KEYS + BOOL_KEYS + ('schemaVersion',)


def entry_keys() -> tuple:
    from foamflow.base.solidification.entry import SolidificationEntry
    return tuple(f.name for f in dataclasses.fields(SolidificationEntry))


def entry_dict(e) -> dict:
    """A SolidificationEntry as a plain dict (a NaN the page parsed from bad
    text stays a float; the page never saves one)."""
    out = dataclasses.asdict(e)
    out['cellZones'] = list(out['cellZones'])
    return out


def _refuse(field: str, message: str, code: str = None, **extra):
    if code is None:       # FF-0741: the published code; the family's word stays as the reason
        code, extra = 'schema_refused', {'reason': 'value_refused', **extra}
    raise ValidationFailed(f'{field}: {message}', errors=[FieldError(field, code, message, **extra)])


def entry_from_dict(d: dict, where: str = 'entry', region: str = None):
    """A SolidificationEntry from a plain dict; unknown keys and wrong types are
    ``validation_failed`` naming ``<where>.<key>``. Keys left out take the
    entry's defaults; ``region`` (when given) is the region the entry is in."""
    from foamflow.base.solidification.entry import SolidificationEntry
    if not isinstance(d, dict):
        _refuse(where, 'an object is required', 'wrong_type', reason='type_refused')
    known = entry_keys()
    values = {}
    for key, value in d.items():
        field = f'{where}.{key}'
        if key not in known:
            _refuse(field, 'unknown key', 'unknown_field', reason='unknown_key')
        if value is None and key in NOT_NULL:
            _refuse(field, 'a value is required', 'missing', reason='type_refused')
        if value is None:
            values[key] = None
        elif key in NUMBER_KEYS:
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                _refuse(field, 'a number or null is required', 'wrong_type', reason='type_refused')
            values[key] = float(value)
        elif key in TEXT_KEYS:
            if not isinstance(value, str):
                _refuse(field, 'a string is required', 'wrong_type', reason='type_refused')
            values[key] = value
        elif key in BOOL_KEYS:
            if not isinstance(value, bool):
                _refuse(field, 'a boolean is required', 'wrong_type', reason='type_refused')
            values[key] = value
        elif key in INT_KEYS:
            if isinstance(value, bool) or not isinstance(value, int):
                _refuse(field, 'an integer or null is required', 'wrong_type', reason='type_refused')
            values[key] = value
        else:   # cellZones
            if not isinstance(value, list) or not all(isinstance(z, str) for z in value):
                _refuse(field, 'a list of cell zone names is required', 'wrong_type', reason='type_refused')
            values[key] = list(value)
    if region is not None:
        if values.get('region', region) != region:
            _refuse(f'{where}.region', f'the entry is listed under region {region!r}')
        values['region'] = region
    return SolidificationEntry(**values)


def _offer_dict(o) -> dict:
    return {'index': o.index, 'name': o.name, 'region': o.region, 'text': o.text, 'promotable': o.promotable,
            'needs_region_choice': o.needs_region_choice, 'blockers': list(o.blockers)}


def _check_ops(pending) -> list:
    ops = []
    for i, op in enumerate(pending or []):
        where = f'pending[{i}]'
        if not isinstance(op, dict) or op.get('action') not in ('promote', 'undo'):
            _refuse(f'{where}.action', "one of 'promote', 'undo' is required", 'not_a_choice', reason='choice_refused')
        if op['action'] == 'promote':
            extra = set(op) - {'action', 'index', 'per_region'}
            index = op.get('index')
            if isinstance(index, bool) or not isinstance(index, int):
                _refuse(f'{where}.index', 'an integer is required', 'wrong_type', reason='type_refused')
            per_region = op.get('per_region', False)
            if not isinstance(per_region, bool):
                _refuse(f'{where}.per_region', 'a boolean is required', 'wrong_type', reason='type_refused')
            ops.append(('promote', index, per_region))
        else:
            extra = set(op) - {'action', 'region', 'name'}
            region, name = op.get('region'), op.get('name')
            if not isinstance(region, str) or not isinstance(name, str):
                _refuse(f'{where}.name', 'region and name (strings) are required', 'wrong_type', reason='type_refused')
            ops.append(('undo', region, name))
        if extra:
            _refuse(f'{where}.{sorted(extra)[0]}', 'unknown key', 'unknown_field', reason='unknown_key')
    return ops


def op_dict(op: tuple) -> dict:
    """The page's staged step tuple as the plain dict ``pending`` takes."""
    if op[0] == 'promote':
        return {'action': 'promote', 'index': op[1], 'per_region': bool(op[2])}
    return {'action': 'undo', 'region': op[1], 'name': op[2]}


def replay(db, ops) -> list:
    """Apply the staged promotions in order; returns what the last Promote created
    (``ValueError`` when the project refuses one)."""
    from foamflow.coredb.solidification_db import SolidificationDB
    created = []
    for op in ops:
        if op[0] == 'promote':
            created = SolidificationDB.promote(op[1], db, per_region=op[2])
        else:
            SolidificationDB.undo_promotion(op[1], op[2], db)
            created = []
    return created


def _state(db, region: str) -> dict:
    from foamflow.coredb.solidification_db import SolidificationDB
    entries = SolidificationDB.entries_in_region(region, db)
    return {'region': region,
            'entries': [entry_dict(e) for e in entries],
            'offers': [_offer_dict(o) for o in SolidificationDB.promotion_offers(db, region)],
            'undo': [e.name for e in entries if e.promotedFromAdditional]}


def get(region: str = None, pending: list = None) -> dict:
    """{regions, region, entries, offers, undo, created}: the region (the first
    one when left out) as the project would hold it after ``pending``."""
    from foamflow.coredb import coredb
    from ..transaction import require_case
    db = require_case()
    regions = list(db.getRegions())
    if region is None:
        region = regions[0] if regions else ''
    elif region not in regions:
        from ..errors import NotFound
        raise NotFound(f'region: {region!r} is not a region of this case', field='region')
    ops = _check_ops(pending)
    if not ops:
        return {'regions': regions, **_state(db, region), 'created': []}
    out = None
    try:
        with coredb.CoreDB() as look:
            created = replay(look, ops)
            out = {'regions': regions, **_state(look, region), 'created': [entry_dict(e) for e in created]}
            raise coredb.Cancel      # a look, never a write: the transaction rolls back
    except ValueError as ex:
        raise ValidationFailed(str(ex), errors=[FieldError('pending', 'schema_refused', str(ex), reason='refused')], cause=ex)
    return out


def _problems(entries) -> list:
    """The value checks the page runs at OK that hold without the region's
    material (bounds, enums, names; a name used twice in one region)."""
    from foamflow.base.solidification.entry import validate_entry_values
    out = []
    names = [e.name for e in entries]
    for e in entries:
        bad = list(validate_entry_values(e))
        if names.count(e.name) > 1:
            bad.append(f"The name '{e.name}' is already used in this region.")
        out += [f'{e.name}: {p}' for p in bad]
    return out


def gate_lines(entry, facts) -> list:
    """The page's Checks text: one line per gate of the entry (and its notes)."""
    from foamflow.base.solidification.entry import resolve
    from foamflow.base.solidification.gates import evaluate_gates
    res = resolve(entry, facts.material)
    out = []
    for r in evaluate_gates(entry, facts, res):
        out.append(f'[{"ok" if r.ok else "REFUSED"}] {r.name}' + (f': {r.reason}' if r.reason else ''))
        out += [f'    note: {w}' for w in r.warnings]
    return out


def check(entry: dict, region: str = None) -> dict:
    """{problems, gates}: the value checks of one entry against its region's
    material and solver module, and the gate lines the page's Checks box shows."""
    from foamflow.base.solidification.entry import validate_entry_values
    from foamflow.coredb.solidification_db import region_facts
    from ..transaction import require_case
    db = require_case()
    if region is None:
        region = entry.get('region', '') if isinstance(entry, dict) else ''
    if region not in list(db.getRegions()):
        from ..errors import NotFound
        raise NotFound(f'region: {region!r} is not a region of this case', field='region')
    e = entry_from_dict(entry, 'entry', region)
    facts = region_facts(db, region)
    return {'problems': validate_entry_values(e, facts.material, facts.solver_module),
            'gates': gate_lines(e, facts)}


def save(changes: list = None, pending: list = None) -> dict:
    """SolidificationMeltingPage.save: ``changes`` is ``[{region, removed:
    [names], entries: [entry dicts]}]`` (the changed or added entries of the
    region), ``pending`` the staged Promote / Undo promotion steps, applied
    first. One transaction; a refusal of the project writes nothing."""
    from foamflow.coredb import coredb
    from foamflow.coredb.solidification_db import SolidificationDB
    ops = _check_ops(pending)
    db = coredb.CoreDB()
    regions = list(db.getRegions())
    plan = []
    for i, change in enumerate(changes or []):
        where = f'changes[{i}]'
        if not isinstance(change, dict):
            _refuse(where, 'an object is required', 'wrong_type', reason='type_refused')
        extra = set(change) - {'region', 'removed', 'entries'}
        if extra:
            _refuse(f'{where}.{sorted(extra)[0]}', 'unknown key', 'unknown_field', reason='unknown_key')
        region = change.get('region')
        if not isinstance(region, str) or region not in regions:
            _refuse(f'{where}.region', f'{region!r} is not a region of this case')
        removed = change.get('removed') or []
        if not isinstance(removed, list) or not all(isinstance(n, str) for n in removed):
            _refuse(f'{where}.removed', 'a list of entry names is required', 'wrong_type', reason='type_refused')
        raw = change.get('entries') or []
        if not isinstance(raw, list):
            _refuse(f'{where}.entries', 'a list of entries is required', 'wrong_type', reason='type_refused')
        entries = [entry_from_dict(d, f'{where}.entries[{j}]', region) for j, d in enumerate(raw)]
        bad = _problems(entries)
        if bad:
            raise ValidationFailed('\n'.join(bad), errors=[FieldError(f'{where}.entries', 'schema_refused', p, reason='value_refused')
                                                          for p in bad])
        plan.append((region, removed, entries))
    result = {'removed': [], 'saved': [], 'promoted': []}
    try:
        # the staged promotions first: the working copy was taken from their result
        result['promoted'] = [e.name for e in replay(db, ops)]
        for region, removed, entries in plan:
            for name in removed:      # a rename moves the entry, never copies it
                if SolidificationDB.remove(region, name, db):
                    result['removed'].append({'region': region, 'name': name})
            for e in entries:
                SolidificationDB.save(e, db)
                result['saved'].append({'region': region, 'name': e.name})
    except ValueError as ex:
        raise ValidationFailed(str(ex), errors=[FieldError('changes', 'schema_refused', str(ex), reason='refused')], cause=ex)
    return result


_ENTRY_SCHEMA = 'an entry: the fields of SolidificationEntry (region, name, enabled, cellZoneScope, cellZones, ' \
                'initialState, initialFraction, Tsol, Tliq, L, numericalMushyHalfWidth, Cu, q, relax, alpha1e, ' \
                'thermoMode, CpRef, rhoRef, beta, useBuoyancy, promotedFromAdditional, promotedFromYamlIndex, ' \
                'promotedFromYaml, schemaVersion)'
_PENDING = ("the staged steps in order: {action: 'promote', index, per_region} | "
            "{action: 'undo', region, name}")


def operations() -> list:
    from ..operations import Operation, Param
    src = 'foamflow/view/setup/models/phase_change/solidification_melting_page.py '
    return [
        Operation('models.solidification.get', 'models', get,
                  (Param('region', 'string', required=False, nullable=True,
                         description='the region (left out: the first one)'),
                   Param('pending', 'array', required=False, nullable=True, description=_PENDING)),
                  result='object', errors=('validation_failed', 'not_found', 'no_case'),
                  description='{regions, region, entries, offers, undo, created}: the region as the project '
                              'would hold it after the staged steps (' + _ENTRY_SCHEMA + '; an offer: {index, '
                              'name, region, text, promotable, needs_region_choice, blockers})',
                  source=src + 'SolidificationMeltingPage.load/_staged/_refresh_banner/promote/undo'),
        Operation('models.solidification.check', 'models', check,
                  (Param('entry', 'object', description=_ENTRY_SCHEMA),
                   Param('region', 'string', required=False, nullable=True,
                         description="the entry's region (left out: the entry's own)")),
                  result='object', errors=('validation_failed', 'not_found', 'no_case'),
                  description="{problems, gates}: the entry's value checks against its region's material and "
                              "solver module, and the page's Checks lines",
                  source=src + 'SolidificationMeltingPage.problems/gate_lines'),
        Operation('models.solidification.save', 'models', save,
                  (Param('changes', 'array', required=False, nullable=True,
                         description='[{region, removed: [names], entries: [entries]}]: per region the entries '
                                     'removed (a rename removes the old name) and the entries changed or added'),
                   Param('pending', 'array', required=False, nullable=True, description=_PENDING)),
                  result='object', errors=('validation_failed', 'no_case', 'persistence_failed'),
                  description='{removed, saved, promoted}: the dialog OK in one transaction (a refusal of the '
                              'project names its reason and writes nothing)',
                  writes=True, transaction='command', source=src + 'SolidificationMeltingPage.save'),
    ]


# local API review G-S1: models.solidification.save writes every region, so the etag of models.solidification.get and
# of the save covers every region's stored entries (no staged steps), whatever region the get was asked
# for (foamflow/commands/concurrency.py etag_of).
def _etag_value() -> list:
    first = get()
    return [first] + [get(region=r) for r in first['regions'] if r != first['region']]


from .. import concurrency as _concurrency  # noqa: E402
_concurrency.etag_of('models.solidification.get', _etag_value)

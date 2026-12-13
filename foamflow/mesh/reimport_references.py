# -*- coding: utf-8 -*-
"""What still names a patch, cell zone or region that is gone (HO3 wave 4 lane W4B, plan G7).

A .foammesh re-import that removes a patch, cell zone or region used to reset every monitor, user-defined
scalar and particle-tracking setting of the project, as on any new mesh. Now (owner, wave 4) it resets only
the entries that name a removed item, by its stable id (bcid, czid, region name), and lists them:

* force monitors whose boundaries list holds a removed boundary, or whose region is gone;
* point monitors snapped onto a removed boundary, or in a region that is gone;
* surface monitors on a removed boundary, volume monitors on a removed cell zone;
* function-object monitors whose settings name a removed patch or zone;
* user-defined scalars of a region that is gone;
* particle injections on a removed boundary (patch, patch flow rate) or cell zone, and cloud-field
  patch entries that name a removed patch exactly (a pattern such as ``.*`` names no patch).

Expressions are not reset (they are the person's text); one that still names a removed patch or zone is
listed, and the Save-time check refuses a save that leaves it so.

The Save-time check (rule ``U-HO3-MISSING-REFERENCE``, owned by every operation that writes one of these
references) refuses a save after which something names a boundary or cell zone id, or a region, that the
project does not have, or an expression names a patch or zone a re-import removed (the names are kept in
``constant/foamflow_reimport_removed.json``). Only what the save itself brings in is refused (save_rules:
a message that was there before the save does not refuse it). The message says what is named, why it is
refused, and what makes the save accepted.
"""
from __future__ import annotations

import json
import logging
import re
from pathlib import Path
from typing import Iterable, List, Optional

logger = logging.getLogger(__name__)

RULE_ID = 'U-HO3-MISSING-REFERENCE'
REMOVED_FILE_NAME = 'foamflow_reimport_removed.json'

KIND_FORCE = 'force monitor'
KIND_POINT = 'point monitor'
KIND_SURFACE = 'surface monitor'
KIND_VOLUME = 'volume monitor'
KIND_FUNCTION_OBJECT = 'function-object monitor'
KIND_SCALAR = 'user-defined scalar'
KIND_INJECTION = 'particle injection'
KIND_CLOUD_PATCH = 'particle patch entry'
KIND_EXPRESSION = 'expression'
KIND_FUNCTION = 'expression function'

OWNER_OPS = ('monitors.force.create', 'monitors.force.edit', 'monitors.point.create', 'monitors.point.edit',
             'monitors.surface.create', 'monitors.surface.edit', 'monitors.volume.create', 'monitors.volume.edit',
             'monitors.function_object.create', 'monitors.function_object.edit',
             'models.user_defined_scalars.save', 'models.dpm.save',
             'expressions.expression.add', 'expressions.expression.edit', 'expressions.function.save')

_EXPRESSION_SKIP = frozenset({'name', 'uuid', 'type', 'dimensions', 'resultType', 'description'})
_PLAIN_NAME = re.compile(r'[A-Za-z0-9_.:-]+')


def _local(tag) -> str:
    return tag.split('}')[-1] if isinstance(tag, str) else ''


def _child(element, tag) -> Optional[str]:
    for c in element:
        if _local(c.tag) == tag:
            return (c.text or '').strip()
    return None


def _children(element, tag) -> list:
    return [c for c in element if _local(c.tag) == tag]


def _db(db=None):
    if db is not None and hasattr(db, 'getElements') and hasattr(db, 'getRegions'):
        return db
    from foamflow.coredb.coredb import CoreDB
    return CoreDB()


def _named(text: str, names: Iterable[str]) -> List[str]:
    """The names of ``names`` that ``text`` holds as whole words."""
    out = []
    for n in names:
        if n and re.search(r'(?<![A-Za-z0-9_])' + re.escape(n) + r'(?![A-Za-z0-9_])', text or ''):
            out.append(n)
    return out


# ------------------------------------------------------------------------------------- what exists
class _Present:
    """The ids and names the project has now."""

    def __init__(self, db):
        self.regions = set(db.getRegions())
        self.bcids, self.czids, self.patches, self.zones = set(), set(), set(), set()
        for r in db.getElements('/regions/region'):
            for b in r.iter():
                tag = _local(b.tag)
                if tag == 'boundaryCondition' and b.get('bcid'):
                    self.bcids.add(b.get('bcid'))
                    name = _child(b, 'name')
                    if name:
                        self.patches.add(name)
                elif tag == 'cellZone' and b.get('czid'):
                    self.czids.add(b.get('czid'))
                    name = _child(b, 'name')
                    if name:
                        self.zones.add(name)

    def bcid(self, value) -> bool:
        return not value or value == '0' or value in self.bcids

    def czid(self, value) -> bool:
        return not value or value == '0' or value in self.czids


# ------------------------------------------------------------------------------------- the scan
def _found(kind, name, element, reason, remove=True) -> dict:
    return {'kind': kind, 'name': name, 'reason': reason, 'element': element, 'remove': remove}


def _monitorName(e) -> str:
    return _child(e, 'name') or e.get('name') or '?'


def scan(db=None, removedNames: Iterable[str] = ()) -> List[dict]:
    """Every entry that names a boundary, cell zone or region the project does not have, or (for text) a
    patch or zone name in ``removedNames``: ``[{kind, name, reason, element, remove}]``. ``remove`` says
    whether a re-import resets it (monitors, scalars, particle tracking) or only lists it (expressions)."""
    db = _db(db)
    have = _Present(db)
    removed = sorted({n for n in removedNames if n and n not in have.patches and n not in have.zones})
    out: List[dict] = []

    def elements(xpath):
        try:
            return db.getElements(xpath)
        except Exception:  # noqa: BLE001 - a part the case does not have names nothing
            return []

    for e in elements('/monitors/forces/forceMonitor'):
        ids = (_child(e, 'boundaries') or '').split()
        gone = [b for b in ids if not have.bcid(b)]
        region = _child(e, 'region')
        if gone:
            out.append(_found(KIND_FORCE, _monitorName(e), e, f'boundary {", ".join(gone)} is gone'))
        elif region is not None and region not in have.regions:
            out.append(_found(KIND_FORCE, _monitorName(e), e, f'region "{region}" is gone'))
    for e in elements('/monitors/points/pointMonitor'):
        snap = _child(e, 'snapOntoBoundary') == 'true'
        region = _child(e, 'region')
        if snap and not have.bcid(_child(e, 'boundary')):
            out.append(_found(KIND_POINT, _monitorName(e), e, f'boundary {_child(e, "boundary")} is gone'))
        elif region is not None and region not in have.regions:
            out.append(_found(KIND_POINT, _monitorName(e), e, f'region "{region}" is gone'))
    for e in elements('/monitors/surfaces/surfaceMonitor'):
        if not have.bcid(_child(e, 'surface')):
            out.append(_found(KIND_SURFACE, _monitorName(e), e, f'boundary {_child(e, "surface")} is gone'))
    for e in elements('/monitors/volumes/volumeMonitor'):
        if not have.czid(_child(e, 'volume')):
            out.append(_found(KIND_VOLUME, _monitorName(e), e, f'cell zone {_child(e, "volume")} is gone'))
    if removed:
        for parent in elements('/monitors/functionObjects'):
            for e in list(parent):
                text = ' '.join(t for t in e.itertext() if t)
                hit = _named(text, removed)
                if hit:
                    out.append(_found(KIND_FUNCTION_OBJECT, _monitorName(e) if _child(e, 'name') else _local(e.tag),
                                      e, f'names {", ".join(hit)}, which is gone'))

    for e in elements('/models/userDefinedScalars/scalar'):
        if e.get('scalarID') == '0':
            continue
        region = _child(e, 'region')
        if region is not None and region not in have.regions:
            out.append(_found(KIND_SCALAR, _child(e, 'fieldName') or '?', e, f'region "{region}" is gone'))

    for dpm in elements('/models/DPMModels'):
        for e in dpm.iter():
            tag = _local(e.tag)
            if tag == 'injection':
                kind = _child(e, 'type')
                props = next(iter(_children(e, 'injectorProperties')), None)
                if props is None:
                    continue
                if kind in ('surface', 'patchFlowRate'):
                    leaf = next(iter(_children(props, 'surfaceInjection' if kind == 'surface'
                                               else 'patchFlowRateInjection')), None)
                    bcid = _child(leaf, 'surface') if leaf is not None else None
                    if not have.bcid(bcid):
                        out.append(_found(KIND_INJECTION, _child(e, 'name') or '?', e, f'boundary {bcid} is gone'))
                elif kind == 'cellZone':
                    leaf = next(iter(_children(props, 'cellZoneInjection')), None)
                    zone = _child(leaf, 'cellZone') if leaf is not None else None
                    if zone and zone in removed:
                        out.append(_found(KIND_INJECTION, _child(e, 'name') or '?', e,
                                          f'cell zone "{zone}" is gone'))
            elif tag == 'entry' and removed:
                patch = _child(e, 'patch')
                if patch and _PLAIN_NAME.fullmatch(patch) and patch in removed:
                    out.append(_found(KIND_CLOUD_PATCH, patch, e, f'patch "{patch}" is gone'))

    if removed:
        for e in elements('/expressions/*'):
            tag = _local(e.tag)
            if tag not in ('expression', 'function'):
                continue
            text = ' '.join(t for c in e.iter() if _local(c.tag) not in _EXPRESSION_SKIP
                            for t in [c.text or ''] if t.strip())
            hit = _named(text, removed)
            if hit:
                out.append(_found(KIND_EXPRESSION if tag == 'expression' else KIND_FUNCTION,
                                  _child(e, 'name') or '?', e, f'its text names {", ".join(hit)}, which is gone',
                                  remove=False))
    return out


def describe(found: dict) -> dict:
    """The JSON-able part of a scan entry (the report's and the API's)."""
    return {k: found[k] for k in ('kind', 'name', 'reason')} | {'reset': bool(found['remove'])}


# ------------------------------------------------------------------------------------- the reset
def reset(found: List[dict], db=None) -> List[dict]:
    """Remove the entries a re-import resets (``remove``); returns what was reset. A user-defined scalar
    goes through UserDefinedScalarsDB (its observers clear what follows it)."""
    from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
    db = _db(db)
    done = []
    with db:
        for f in found:
            if not f['remove']:
                continue
            e = f['element']
            parent = e.getparent()
            if parent is None:
                continue
            if f['kind'] == KIND_SCALAR and e.get('scalarID'):
                try:
                    UserDefinedScalarsDB.removeUserDefinedScalar(db, e.get('scalarID'))
                except LookupError:
                    continue
            else:
                parent.remove(e)
            done.append(describe(f))
        if done:
            db.increaseConfigCount()
    return done


# ------------------------------------------------------------------------------------- removed names
def _removedPath(caseRoot=None) -> Optional[Path]:
    try:
        if caseRoot is None:
            from foamflow.openfoam.file_system import FileSystem
            if not FileSystem.hasCase():
                return None
            return Path(FileSystem.constantPath()) / REMOVED_FILE_NAME
        return Path(caseRoot) / 'constant' / REMOVED_FILE_NAME
    except Exception:  # noqa: BLE001 - no case: no names
        return None


def removedNames(caseRoot=None) -> List[str]:
    """The patch and zone names re-imports removed from the open case (kept for the Save check)."""
    path = _removedPath(caseRoot)
    if path is None or not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return []
    return [str(n) for n in (data.get('names') or []) if isinstance(n, str) and n]


def rememberRemoved(names: Iterable[str], caseRoot=None) -> List[str]:
    """Add ``names`` to the case's removed names, dropping any the mesh has again. Returns the list."""
    path = _removedPath(caseRoot)
    if path is None:
        return []
    have = _Present(_db())
    keep = sorted({n for n in list(removedNames(caseRoot)) + [n for n in names if n]
                   if n not in have.patches and n not in have.zones})
    try:
        if keep:
            path.write_text(json.dumps({'version': 1, 'names': keep}, indent=2), encoding='utf-8')
        else:
            path.unlink(missing_ok=True)
    except OSError:
        logger.warning('removed names of the re-import not written', exc_info=True)
    return keep


# ------------------------------------------------------------------------------------- the Save check
def saveCheck(db=None) -> List[str]:
    """The rule's messages: one per entry that names something the project does not have."""
    msgs = []
    for f in scan(db, removedNames()):
        msgs.append(f'{f["kind"].capitalize()} "{f["name"]}" names something the mesh no longer has: {f["reason"]}. '
                    f'Refused because OpenFOAM would stop on a patch or zone that does not exist. Choose an existing '
                    f'patch or cell zone (or remove the name from the text) and save again.')
    return msgs


def registerSaveRule():
    from foamflow.commands import save_rules
    if RULE_ID in {r.id for r in save_rules.rules()}:
        return
    save_rules.register(save_rules.SaveRule(
        RULE_ID, OWNER_OPS, saveCheck, source='foamflow/mesh/reimport_references.py:saveCheck',
        register_ids=('HO3-W4B-5',)))


# ------------------------------------------------- HO3 lane W5 (owner decision 2026-12-07, item 4; module tail)
# A removed patch or zone name is matched only where the syntax refers to a patch or zone, never as a free-text
# whole word (a patch named ``p`` no longer flags every expression that uses the pressure field ``p``):
#
# * FoamFlow's expression grammar (base/expressions/parser.py) has one patch-reference form: the second
#   argument of ``patchAverage(f, patch)`` / ``patchMin`` / ``patchMax`` (parser.PATCH_STAT_FUNCTIONS, X1b;
#   type_checker.py and patch_context._walk_values read it the same way). FoamFlow writes it for v13 as
#   ``boundaryMesh().findIndex("<patch>")`` followed by a FatalError when the index is negative
#   (base/expressions/boundary_codegen._stat_decls; v13 polyBoundaryMesh.H:176), so a removed patch there
#   stops the run. The grammar has no zone-reference form. Saved expressions, user-function bodies and the
#   boundary-expression bindings (custom_boundary_conditions.json, ``text`` / ``function_call``) are parsed
#   with that grammar; the field name ``p`` is a FieldRef, never a patch.
# * Function-object monitors: the ``patches`` element (bcids, or names) and, in ``options`` and the custom
#   object's typed ``entries`` (an OpenFOAM dictionary, function_objects/custom.parseEntries), the v13 keys
#   that name a patch or zone: ``patch`` and ``patches`` (polyBoundaryMesh::patchSet, polyBoundaryMesh.C:
#   841-847; surfaceFieldValue ``select patch``, surfaceFieldValue.C:60-63,617-619), ``faceZone``
#   (generatedFaceZone.C:78) and ``cellZone`` (generatedCellZone.C:98-113). A quoted pattern (wordRe) names no
#   patch by itself and is not matched.
#
# A real broken reference is refused at Save (the rule's message names it, where it is used, why, and what
# makes the save accepted). A text the check cannot parse (an expression the grammar refuses, entries that are
# not an OpenFOAM dictionary) is listed for review when it mentions a removed name as a word, and never
# refused (``review``: True; the re-import lists it under ``referencesReview``).
# Appended so no cited line moves (FF-H712).
KIND_BINDING = 'boundary expression'
V13_PATCH_KEYS = ('patch', 'patches')
V13_ZONE_KEYS = ('cellZone', 'faceZone')
_scan_noW5 = scan
_W4B_TEXT_KINDS = (KIND_FUNCTION_OBJECT, KIND_EXPRESSION, KIND_FUNCTION)


class _Grammar:
    """The parser's symbols for a reference scan: the patch context (so patchAverage/Min/Max parse), the
    project's user functions, and no symbol table (a dotted name follows the parser's default rule)."""
    context = 'patch'

    def __init__(self, functions=()):
        self.functions = frozenset(functions)

    def has(self, _name) -> bool:
        return False


def expressionPatchReferences(text: str, functions=()) -> List[tuple]:
    """``[(function, field, patch)]``: every patch the expression ``text`` names, in FoamFlow's grammar
    (the second argument of patchAverage / patchMin / patchMax). Raises ExpressionError when the text does
    not parse, or a patch argument is not a name."""
    from foamflow.base.expressions import ExpressionSyntaxError
    from foamflow.base.expressions.ast_model import BinOp, Call, Component, FieldRef, UnaryOp
    from foamflow.base.expressions.parser import PATCH_STAT_FUNCTIONS, parse
    node = parse(text or '', _Grammar(functions))
    out: List[tuple] = []

    def walk(n):
        if isinstance(n, Call):
            if n.fn in PATCH_STAT_FUNCTIONS:
                if len(n.args) != 2 or not isinstance(n.args[1], FieldRef):
                    raise ExpressionSyntaxError(f'{n.fn}(field, patch) takes a patch name', n.col_offset)
                f = n.args[0].name if isinstance(n.args[0], FieldRef) else '?'
                out.append((n.fn, f, n.args[1].name))
            for a in n.args:
                walk(a)
        elif isinstance(n, BinOp):
            walk(n.left)
            walk(n.right)
        elif isinstance(n, UnaryOp):
            walk(n.operand)
        elif isinstance(n, Component):
            walk(n.field)
    walk(node)
    return out


def _reviewEntry(kind, name, element, mentioned, why) -> dict:
    return dict(_found(kind, name, element,
                       f'mentions {", ".join(mentioned)}, which is gone, but {why}; check it (not refused)',
                       remove=False), review=True)


def _textHits(kind, name, element, text, removed, functions) -> List[dict]:
    """The scan entries of one expression text: a refusable entry per removed patch it references, or a
    review entry when it does not parse and mentions a removed name as a word."""
    from foamflow.base.expressions import ExpressionError
    if not (text or '').strip():
        return []
    try:
        refs = expressionPatchReferences(text, functions)
    except (ExpressionError, RecursionError, ValueError) as e:
        mentioned = _named(text, removed)
        return [_reviewEntry(kind, name, element, mentioned, f'FoamFlow could not read it as an expression ({e})')] \
            if mentioned else []
    gone = [r for r in refs if r[2] in removed]
    if not gone:
        return []
    uses = ', '.join(f'{fn}({f}, {p})' for fn, f, p in gone)
    return [dict(_found(kind, name, element, f'{uses} names patch {", ".join(sorted({r[2] for r in gone}))}, '
                                             f'which is gone', remove=False), review=False)]


def _plainNames(value) -> List[str]:
    """The plain patch / zone names of a v13 entry value: a word, or a list of words; a quoted pattern
    (wordRe) and a dictionary (a zone generator) name none."""
    if isinstance(value, str):
        items = value.replace('(', ' ').replace(')', ' ').split()
    elif isinstance(value, (list, tuple)):
        items = [v for v in value if isinstance(v, str)]
    else:
        return []
    return [i for i in items if _PLAIN_NAME.fullmatch(i)]


def _dictReferences(data, removed) -> List[str]:
    """``['patch outlet', 'cellZone porous', ...]``: the removed names ``data`` (a dict of v13 entries,
    nested) holds under a key that names a patch or zone."""
    out: List[str] = []
    if isinstance(data, dict):
        for k, v in data.items():
            if k in V13_PATCH_KEYS + V13_ZONE_KEYS:
                for n in _plainNames(v):
                    if n in removed:
                        out.append(f'{k} {n}')
            if isinstance(v, (dict, list, tuple)):
                out += _dictReferences(v, removed)
    elif isinstance(data, (list, tuple)):
        for v in data:
            if isinstance(v, (dict, list, tuple)):
                out += _dictReferences(v, removed)
    return out


def _functionObjectHits(e, have, removed) -> List[dict]:
    name = _monitorName(e) if _child(e, 'name') else _local(e.tag)
    hits = []
    for token in (_child(e, 'patches') or '').split():
        if token in removed:
            hits.append(f'patches {token}')
        elif token.isdigit() and not have.bcid(token) and token not in have.patches:
            hits.append(f'patches: boundary {token}')
    options = {}
    text = _child(e, 'options')
    if text:
        try:
            options = json.loads(text)
        except ValueError:
            options = {}
    hits += _dictReferences({k: v for k, v in options.items() if k != 'entries'}, removed)
    entries = options.get('entries') if isinstance(options, dict) else None
    if isinstance(entries, str) and entries.strip():
        from foamflow.openfoam.function_objects.custom import parseEntries
        try:
            parsed = parseEntries(entries)
        except Exception as exc:  # noqa: BLE001 - CustomFunctionObjectError or a parser fault: review only
            mentioned = _named(entries, removed)
            return ([_found(KIND_FUNCTION_OBJECT, name, e, f'names {", ".join(hits)}, which is gone')]
                    if hits else []) + ([_reviewEntry(KIND_FUNCTION_OBJECT, name, e, mentioned,
                                                      f'its entries are not an OpenFOAM dictionary ({exc})')]
                                        if mentioned else [])
        hits += _dictReferences(parsed, removed)
    return [dict(_found(KIND_FUNCTION_OBJECT, name, e, f'names {", ".join(hits)}, which is gone'), review=False)] \
        if hits else []


def _userFunctionNames(elements) -> List[str]:
    return [n for e in elements if _local(e.tag) == 'function' for n in [_child(e, 'name')] if n]


def _bindingHits(removed, functions) -> List[dict]:
    """Boundary-expression bindings (inline text or a user-function call) that reference a removed patch."""
    try:
        from foamflow.openfoam.boundary_conditions import boundary_expression_binding as beb
        model = beb._open_model()
        bindings = model.expression_bindings() if model is not None else []
    except Exception:  # noqa: BLE001 - no case or no sidecar: no bindings
        return []
    out = []
    for bcid, field, rec in bindings:
        text = rec.get('text') or rec.get('function_call') or ''
        out += _textHits(KIND_BINDING, f'{rec.get("patch", bcid)}/{field}', None, text, removed, functions)
    return out


def _scanW5(db=None, removedNames: Iterable[str] = ()) -> List[dict]:
    """As before for monitors, scalars and particle tracking (by stable id); text and function-object
    settings are matched only where they refer to a patch or zone (see the block comment)."""
    db = _db(db)
    out = [dict(f, review=False) for f in _scan_noW5(db, removedNames) if f['kind'] not in _W4B_TEXT_KINDS]
    have = _Present(db)
    removed = sorted({n for n in removedNames if n and n not in have.patches and n not in have.zones})

    def elements(xpath):
        try:
            return db.getElements(xpath)
        except Exception:  # noqa: BLE001 - a part the case does not have names nothing
            return []

    for parent in elements('/monitors/functionObjects'):
        for e in list(parent):
            out += _functionObjectHits(e, have, removed)
    if not removed:
        return out
    exprs = [e for e in elements('/expressions/*') if _local(e.tag) in ('expression', 'function')]
    functions = _userFunctionNames(exprs)
    for e in exprs:
        tag = _local(e.tag)
        text = _child(e, 'expressionText') if tag == 'expression' else _child(e, 'body')
        out += _textHits(KIND_EXPRESSION if tag == 'expression' else KIND_FUNCTION, _child(e, 'name') or '?', e,
                         text, removed, functions)
    out += _bindingHits(removed, functions)
    return out


_scanW5.__wrapped__ = _scan_noW5
scan = _scanW5
_describe_noW5 = describe


def _describeW5(found: dict) -> dict:
    return dict(_describe_noW5(found), review=bool(found.get('review')))


_describeW5.__wrapped__ = _describe_noW5
describe = _describeW5
_reset_noW5 = reset


def _resetW5(found: List[dict], db=None) -> List[dict]:
    """As before; a review entry or one without a store element (a binding) is never reset."""
    return _reset_noW5([f for f in found if f.get('element') is not None and not f.get('review')], db)


_resetW5.__wrapped__ = _reset_noW5
reset = _resetW5


def reviewList(db=None) -> List[dict]:
    """What mentions a removed name but could not be read: listed for review, never refused."""
    return [describe(f) for f in scan(db, removedNames()) if f.get('review')]


def _saveCheckW5(db=None) -> List[str]:
    """The rule's messages: one per real broken reference (review entries are left out)."""
    msgs = []
    for f in scan(db, removedNames()):
        if f.get('review'):
            continue
        msgs.append(f'{f["kind"].capitalize()} "{f["name"]}" names something the mesh no longer has: {f["reason"]}. '
                    f'Refused because OpenFOAM would stop on a patch or zone that does not exist. Choose an existing '
                    f'patch or cell zone there (or remove the reference) and save again.')
    return msgs


_saveCheckW5.__wrapped__ = saveCheck
saveCheck = _saveCheckW5
# The rule stays W4B's (registerSaveRule above, called from save_rules after this module loaded, so it takes
# this saveCheck). The boundary-expression bind operations are not owners: they write a sidecar the command
# transaction does not roll back, and they refuse an unknown patch themselves (patch_context: unknown patch).

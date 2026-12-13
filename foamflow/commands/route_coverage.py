# -*- coding: utf-8 -*-
"""Which controls of the window have a route: the seam of
``tests/test_app_api_coverage.py`` (``foamflow.commands.coverage_route_ids``).

Two sources:

1. **Families.** Each family sub-package may hold a ``coverage.py`` with
   ``COVERS = {route_id: [control ids]}`` and
   ``NOT_COVERED = {control_id: reason}``. A route id is a registered field
   or operation id; a control id is an ``id`` of
   ``planning/app_api/control_coverage.json``.
2. **Existing layers.** A control the inventory classes ``existing_operation``
   names the operation(s) of an existing layer in its ``operation`` column
   (``results.<sub>.<contract>``, ``setup.<sub>.<contract or function>``,
   ``workflow.<facade member>``, or ``layer:<name>`` when only the layer is
   known). It has a route when every operation it names resolves to a
   registered operation whose schema is not ``open``
   (:func:`resolve_layer_operation`). ``layer:`` rows never resolve. A control
   a family lists in ``NOT_COVERED`` is not wired automatically.

Checks (:func:`report` lists them in ``problems``; :func:`coverage_route_ids`
raises ``ValueError`` when there is any):

* a route id that is neither a registered field nor a registered operation;
* a control id (in ``COVERS`` or ``NOT_COVERED``) that is not in the inventory;
* a control both in some ``COVERS`` and in some ``NOT_COVERED``;
* a ``COVERS`` or ``NOT_COVERED`` that is not a dict.

A control claimed by two or more routes is allowed (every route must be
registered, as for any claim); :func:`report` counts them (``shared``).
"""
from __future__ import annotations

import collections
import importlib
import json
from pathlib import Path
from typing import Iterable, Optional

APP_ROOT = Path(__file__).resolve().parents[2]
CONTROLS_FILE = APP_ROOT / 'planning' / 'app_api' / 'control_coverage.json'

WORKFLOW_SOURCE = 'foamflow.services.workflow_api_facade.WorkflowAPIFacade.'
# Facade members the inventory names that are not operations of their own.
WORKFLOW_ALIASES = {
    'instance': None,               # the singleton accessor: nothing to route
    'caseRoot': 'get_case_root',    # class-level duplicate of get_case_root (case.root)
}


def load_controls(path: Optional[Path] = None) -> dict:
    """``{control id: row dict}`` of the inventory."""
    data = json.loads(Path(path or CONTROLS_FILE).read_text(encoding='utf-8'))
    cols = data['columns']
    return {row[0]: dict(zip(cols, row)) for row in data['controls']}


def family_coverage(packages: Optional[Iterable[str]] = None) -> list:
    """``[(family, COVERS, NOT_COVERED)]`` of every family sub-package that has
    a ``coverage`` module, in discovery order."""
    from .registry import family_packages, has_submodule
    out = []
    for name in (family_packages() if packages is None else packages):
        if not has_submodule(name, 'coverage'):
            continue
        mod = importlib.import_module(f'foamflow.commands.{name}.coverage')
        out.append((name, getattr(mod, 'COVERS', {}), getattr(mod, 'NOT_COVERED', {})))
    return out


def _by_source(registry, predicate) -> list:
    return sorted(op_id for op_id, op in registry.operations.items() if predicate(op.source or ''))


def resolve_layer_operation(name: str, registry) -> Optional[list]:
    """The registered operation ids an inventory operation name stands for.
    ``[]`` when the name needs no route of its own (``workflow.instance``);
    None when nothing registered matches."""
    name = name.strip()
    if not name or name.startswith('layer:'):
        return None
    if name in registry.operations:
        return [name]
    head, _, rest = name.partition('.')
    if head == 'workflow':
        member = WORKFLOW_ALIASES.get(rest, rest)
        if member is None:
            return []
        found = _by_source(registry, lambda s: s == WORKFLOW_SOURCE + member)
        return found or None
    if head in ('results', 'setup') and '.' in rest:
        sub, _, leaf = rest.partition('.')
        prefix = f'{head}.{sub}.'
        found = sorted(op_id for op_id, op in registry.operations.items()
                       if op_id.startswith(prefix) and (op.source or '').endswith(f'[{leaf}]'))
        if not found:   # a plain function of foamflow.services.setup_api.<sub>
            found = _by_source(registry, lambda s: s.split(' [')[0] in (
                f'foamflow.services.setup_api.{sub}.{leaf}', f'foamflow.services.setup_api.{sub}:{leaf}'))
        return found or None
    return None


def _ids(value) -> list:
    if isinstance(value, str):
        return [value]
    return list(value or ())


def report(registry=None, controls: Optional[dict] = None, packages: Optional[Iterable[str]] = None) -> dict:
    """The full picture: ``covered`` ({control: [routes]}), ``existing``
    ({control: [operations]}), ``not_covered`` ({control: reason}),
    ``problems`` (list of text), ``shared`` (controls claimed by two or more
    routes), ``counts``."""
    if registry is None:
        from .registry import default_registry
        registry = default_registry()
    controls = load_controls() if controls is None else controls
    problems = []
    covered = collections.defaultdict(set)
    not_covered = {}
    for family, covers, missing in family_coverage(packages):
        if not isinstance(covers, dict):
            problems.append(f'{family}: COVERS is not a dict')
            covers = {}
        if not isinstance(missing, dict):
            problems.append(f'{family}: NOT_COVERED is not a dict')
            missing = {}
        for route, ids in covers.items():
            if route not in registry.operations and route not in registry.fields:
                problems.append(f'{family}: route {route!r} is not a registered field or operation')
                continue
            for cid in _ids(ids):
                if cid not in controls:
                    problems.append(f'{family}: control {cid!r} (route {route}) is not in control_coverage.json')
                    continue
                covered[cid].add(route)
        for cid, reason in missing.items():
            if cid not in controls:
                problems.append(f'{family}: NOT_COVERED control {cid!r} is not in control_coverage.json')
                continue
            not_covered[cid] = str(reason)
    both = sorted(set(covered) & set(not_covered))
    problems.extend(f'control {cid!r} is both covered ({sorted(covered[cid])}) and in NOT_COVERED'
                    for cid in both)

    existing, unresolved = {}, collections.Counter()
    for cid, row in controls.items():
        if row.get('class') != 'existing_operation' or cid in covered or cid in not_covered:
            continue
        names = [n for n in (row.get('operation') or '').split(',') if n.strip()]
        ops, ok = [], bool(names)
        for n in names:
            found = resolve_layer_operation(n, registry)
            if found is None or any(registry.operations[o].schema == 'open' for o in found):
                ok = False
                unresolved[n.split(':')[0] if n.startswith('layer:') else n] += 1
                break
            ops.extend(found)
        if ok:
            existing[cid] = sorted(set(ops))
    shared = sorted(cid for cid, routes in covered.items() if len(routes) > 1)
    return {'covered': {cid: sorted(r) for cid, r in sorted(covered.items())},
            'existing': existing, 'not_covered': not_covered, 'problems': problems, 'shared': shared,
            'unresolved_existing': dict(unresolved),
            'counts': {'controls': len(controls), 'covered_by_families': len(covered),
                       'covered_by_existing_layers': len(existing), 'not_covered': len(not_covered),
                       'shared': len(shared), 'problems': len(problems)}}


def coverage_route_ids(registry=None, controls: Optional[dict] = None,
                       packages: Optional[Iterable[str]] = None) -> set:
    """The control ids that have a route (families' ``COVERS`` plus the
    existing layers wired automatically). Raises ``ValueError`` listing the
    problems when the families' coverage does not check out."""
    rep = report(registry, controls, packages)
    if rep['problems']:
        shown = '; '.join(rep['problems'][:20])
        more = f' (+{len(rep["problems"]) - 20} more)' if len(rep['problems']) > 20 else ''
        raise ValueError(f'{len(rep["problems"])} coverage problem(s): {shown}{more}')
    return set(rep['covered']) | set(rep['existing'])


__all__ = ['coverage_route_ids', 'report', 'family_coverage', 'resolve_layer_operation', 'load_controls',
           'CONTROLS_FILE']

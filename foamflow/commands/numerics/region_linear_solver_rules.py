# -*- coding: utf-8 -*-
"""The Linear Solvers dialog's rules for one region of a multi-region case (GW.7 lane n1).

A region's group follows the case group until the region states it ("Own settings for this region"); it is then
stored in the region (openfoam/system/region_linear_solvers.py, which the fvSolution writer reads) and written to
system/<region>/fvSolution alone. The controls, the choices, the matrix-kind filter and the refusals are
``linear_solver_rules``', asked for that region: its defaults are the region's writer defaults, and its matrix
kinds are the region's own (a solid's energy equation is a Laplacian, so PCG/DIC runs there; a gas region's is
convective, so it does not).

``describe_regions`` lists the regions and the groups each solves; ``opened`` / ``read`` open a region's groups;
``steps`` are the writes of its changed groups and of the groups returned to the case setting.
"""
from __future__ import annotations

import contextlib

from ..inputs import _steps
from . import linear_solver_rules as rules

SINGLE_REGION_TEXT = ('This case has one region, so the case linear solvers are its solvers. Leave out the region; '
                      'regions have their own settings in a case with two or more regions.')
UNKNOWN_REGION_TEXT = 'No region "{0}" in this case; it is one of {1}.'
NOT_SOLVED_TEXT = ('Region "{region}" does not solve the {group} group: its OpenFOAM 13 module is {module}. '
                   'It takes its own settings for {accepted}.')
BOTH_TEXT = ('Region "{region}": the {group} group is both changed and returned to the case setting. Name it in '
             'groups to keep its own settings, or in follow_case to return it.')


@contextlib.contextmanager
def scope(rname):
    """Every question about the case (defaults, matrix kinds, alpha state) is asked for region ``rname``."""
    from foamflow.openfoam.system.region_linear_solvers import solver_region
    from . import conditions_rules
    token = conditions_rules.set_mp_region(rname)
    try:
        with solver_region(rname):
            yield
    finally:
        conditions_rules.reset_mp_region(token)


def _store():
    from foamflow.openfoam.system import region_linear_solvers
    return region_linear_solvers


def view(db, rname, follow=(), force=()):
    """The store with the case groups read from region ``rname`` where it owns them."""
    return _store().RegionSolverView(db, rname, follow, force)


def own_groups(db, rname) -> list:
    return _store().own_groups(db, rname)


def listed_groups(db, rname) -> list:
    """The groups the region solves, plus any it stores and no longer solves (so it can be returned)."""
    solved = set(_store().region_groups(rname, db)) | set(own_groups(db, rname))
    return [g for g in rules.GROUP_NAMES if g in solved]


def multi_region(db) -> bool:
    return len(db.getRegions() or []) > 1


def region_label(db, rname) -> str:
    from foamflow.coredb.region_solver_rule import region_role
    return f'{rname} ({region_role(rname, db)})'


def describe_regions(db) -> list:
    """[{region, label, offered, own, note}] of a multi-region case, in region order; [] otherwise."""
    if not multi_region(db):
        return []
    store = _store()
    return [{'region': r, 'label': region_label(db, r), 'offered': listed_groups(db, r),
             'own': own_groups(db, r), 'note': store.region_note(r, db)} for r in db.getRegions()]


def refusal(db, rname, groups=()):
    """(code, field, text) when the case has no such region setting, or None."""
    if not multi_region(db):
        return 'not_applicable', 'region', SINGLE_REGION_TEXT
    regions = list(db.getRegions())
    if rname not in regions:
        return 'not_a_choice', 'region', UNKNOWN_REGION_TEXT.format(rname, ', '.join(f'"{r}"' for r in regions))
    listed = listed_groups(db, rname)
    for group in groups:
        if group not in listed:
            from foamflow.coredb.region_solver_rule import region_solver_module
            note = _store().region_note(rname, db)
            return 'not_applicable', group, note or NOT_SOLVED_TEXT.format(
                region=rname, group=group, module=region_solver_module(rname, db),
                accepted=', '.join(listed) or 'no group')
    return None


def opened(db, rname, group, defaults=None, follow=(), state=None):
    """The region's group as the dialog opens it: its own values, or the case's it follows. Call inside
    ``scope(rname)``."""
    if defaults is None:
        defaults = rules.writer_defaults()
    return rules.opened(view(db, rname, follow), group, defaults, state)


def read(db, rname) -> list:
    """Every listed group of the region as the dialog opens it, with ``own``."""
    own = set(own_groups(db, rname))
    out = []
    with scope(rname):
        defaults = rules.writer_defaults()
        shown = view(db, rname)
        labels = dict(rules.GROUPS)
        for group in listed_groups(db, rname):
            got = rules.describe(shown, rules.opened(shown, group, defaults), labels[group])
            got['own'] = got['stored'] = group in own
            got['changed_on_open'] = bool(got['changed_on_open'] and group in own)
            out.append(got)
    return out


def own_label(rname, group) -> str:
    return f'Linear solvers of region "{rname}" ({group})'


def _tidy(db, rname, left) -> list:
    """Drop the region's emptied linearSolvers / numerics elements."""
    from foamflow.coredb.region_db import RegionDB
    parent = _store().parent_xpath(rname)
    if left or not db.exists(parent):
        return []
    numerics = RegionDB.getXPath(rname) + '/numerics'
    others = [c for c in db.getElement(numerics) if not str(c.tag).endswith('}linearSolvers')]
    return [_steps.remove(parent if others else numerics)]


def steps(db, rname, groups: dict, follow=()) -> list:
    """The writes of region ``rname``: each changed group (group -> values) replaces the region's element, each
    ``follow`` group's element goes (the case setting applies again)."""
    from lxml import etree
    from foamflow.coredb.region_db import RegionDB
    store = _store()
    region, parent = RegionDB.getXPath(rname), store.parent_xpath(rname)
    out = []
    changed = [g for g in rules.GROUP_NAMES if g in groups]
    returned = [g for g in rules.GROUP_NAMES if g in follow and g not in groups]
    for group in returned:
        xpath = store.group_xpath(rname, group, db)
        if db.exists(xpath):
            out.append(_steps.remove(xpath))
    made = False
    for group in changed:
        xpath = store.group_xpath(rname, group, db)
        own_parent, _, name = xpath.rpartition('/')
        if own_parent == parent and not made:
            if not db.exists(region + '/numerics'):
                out.append(_steps.add(region, f'<numerics xmlns="{rules.NS}"/>'))
            if not db.exists(parent):
                out.append(_steps.add(region + '/numerics', f'<linearSolvers xmlns="{rules.NS}"/>'))
            made = True
        xml = rules.group_xml(group, groups[group])
        if name != group:                       # D of a structural region: the linearSolverD element
            el = etree.fromstring(xml.encode('utf-8'))
            el.tag = f'{{{rules.NS}}}{name}'
            xml = etree.tostring(el, encoding='utf-8').decode('utf-8')
        out += [_steps.remove(xpath), _steps.add(own_parent, xml, own_label(rname, group))]
    if returned and not made:
        left = [c for c in (db.getElement(parent) if db.exists(parent) else ())
                if str(c.tag).rpartition('}')[2] not in returned]
        out += _tidy(db, rname, left)
    return out


def stored_xml(db, rname) -> str:
    """The region's stored linearSolvers element as text ('' when it has none): the Per-Region Numerics dialog's
    OK replaces the region's whole ``numerics`` element and puts this back."""
    from lxml import etree
    parent = _store().parent_xpath(rname)
    if not db.exists(parent):
        return ''
    return etree.tostring(db.getElement(parent), encoding='unicode', with_tail=False)


def stored_pair_refusals(db) -> list:
    """``linear_solver_rules.stored_pair_refusals`` for the groups the regions state: (group, key, text), the text
    naming the region."""
    out = []
    for rname, groups in _store().regions_with_own(db):
        with scope(rname):
            defaults = rules.writer_defaults()
            for group in groups:
                w = opened(db, rname, group, defaults)
                out += [(group, key, f'Region "{rname}": {text}') for key, text in w.refused.items()]
    return out


__all__ = ['SINGLE_REGION_TEXT', 'UNKNOWN_REGION_TEXT', 'NOT_SOLVED_TEXT', 'BOTH_TEXT', 'scope', 'view',
           'own_groups', 'listed_groups', 'multi_region', 'region_label', 'describe_regions', 'refusal', 'opened',
           'read', 'own_label', 'steps', 'stored_xml', 'stored_pair_refusals']

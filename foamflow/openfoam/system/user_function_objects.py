#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""The name rule for user function objects (Results > Surfaces / Plots) in a
controlDict ``functions`` dict.

Used by ``ControlDict.build`` (``_mergeUserFunctionObjects``) and by the two
front ends' direct write into the case's ``system/controlDict``, so both put a
user function object under the same name:

* a field function (``mag``, ``components``, ...) whose RESULT some entry
  already computes, under any name: that entry, shared -- never a second one,
  because two function objects storing the same result field (``mag(U)``)
  fight over one registry object (``objectRegistryFunctionObject::store``
  assigns into it, and each one's ``clear`` removes it for the other);
* a name nobody uses: the name itself;
* a name already holding the SAME entry: that entry, written once;
* a name holding a DIFFERENT entry (one FoamFlow generates, or another user
  one): never overwritten; the user one goes to the next free
  ``<name>_user`` / ``<name>_user<N>``.

Entries are compared after ``plain()``: a dict parsed back from the case file
by PyFoam (ints for floats, quoted strings, list proxies) equals the dict it was
written from.  ``libs`` is ignored: the v13 writer moves it to case level.
"""
from __future__ import annotations

USER_SUFFIX = '_user'


def plain(value):
    """``value`` as plain comparable data (dict / list / float / str)."""
    if isinstance(value, bool):
        return 'true' if value else 'false'
    if isinstance(value, (int, float)):
        return float(value)
    if hasattr(value, 'keys'):
        return {str(k): plain(value[k]) for k in value.keys()}
    if isinstance(value, (str, bytes)):
        text = value.decode() if isinstance(value, bytes) else value
        text = text.strip().strip('"')
        try:
            return float(text)
        except ValueError:
            pass
        if text.startswith('(') and text.endswith(')'):     # a vector PyFoam printed
            parts = text[1:-1].split()
            try:
                return [float(p) for p in parts]
            except ValueError:
                return [plain(p) for p in parts]
        return text
    if hasattr(value, 'vals') and not hasattr(value, 'keys'):   # PyFoam Vector / Tensor
        return [plain(v) for v in value.vals]
    if hasattr(value, '__iter__'):
        return [plain(v) for v in value]
    return plain(str(value))


# v13 src/functionObjects/field: fieldExpression types whose output depends only
# on (type, field, result, region), with the defaultFieldName each constructor
# passes to fieldExpression ('' = none).  fieldExpression.C names the result
#   result  if given, else  type(field)  unless field == defaultFieldName (then type).
# components ignores `result`: componentsTemplates.C stores field + componentName.
# Types with further controls (scale, log, pressure, randomise, specieFlux,
# streamFunction, blendingFactor, surfaceInterpolate) are left out: two of
# them on one field may compute different things.
FIELD_EXPRESSIONS = {
    'mag': '', 'magSqr': '', 'components': '', 'tr': '', 'div': '', 'ddt': '',
    'grad': '', 'reconstruct': '', 'volField': '',
    'vorticity': 'U', 'Q': 'U', 'enstrophy': 'U', 'Lambda2': 'U', 'flowType': 'U',
}


def computes(entry):
    """What a field-function entry computes, as (type, region, result names), or
    None for any other entry.  Incidental keys (executeControl, writeControl,
    libs, log, ...) do not enter it."""
    if not hasattr(entry, 'keys'):
        return None
    foType = str(plain(entry.get('type', '')))
    if foType not in FIELD_EXPRESSIONS:
        return None
    default = FIELD_EXPRESSIONS[foType]
    field = str(plain(entry.get('field', default)) or '')
    if not field:
        return None
    region = str(plain(entry.get('region', '')) or '')
    if foType == 'components':
        result = ('components', field)          # field + x/y/z, xx/xy/..., whatever the type
    elif 'result' in entry.keys():
        result = (str(plain(entry['result'])),)
    elif not default or field != default:
        result = (f'{foType}({field})',)
    else:
        result = (foType,)
    return foType, region, result


def sameEntry(a, b) -> bool:
    if not (hasattr(a, 'keys') and hasattr(b, 'keys')):
        return False
    left, right = computes(a), computes(b)
    if left is not None or right is not None:
        return left == right
    left, right = plain(a), plain(b)
    left.pop('libs', None)
    right.pop('libs', None)
    return left == right


def userName(name: str, functions, entry=None) -> str:
    """The name ``entry`` (a user function object called ``name``) goes under in
    ``functions``: the entry that already computes its result (field functions),
    else ``name`` when free or holding the same entry, else the first
    ``<name>_user[N]`` that is free or holds the same entry."""
    key = computes(entry) if entry is not None else None
    if key is not None:
        for existing in list(functions.keys()):
            if computes(functions[existing]) == key:
                return existing
    candidates = [name, name + USER_SUFFIX]
    i = 2
    while True:
        for candidate in candidates:
            if candidate not in functions:
                return candidate
            if entry is not None and sameEntry(functions[candidate], entry):
                return candidate
        candidates = [f'{name}{USER_SUFFIX}{i}']
        i += 1


def mergeIntoCase(functions, entries: dict, remove=(), keep=(), shared=None) -> dict:
    """Merge user ``entries`` ({name: dict}) into a parsed controlDict ``functions``
    dict, in place, by the rule above.  ``remove``: the case names this owner
    wrote before (taken out first, except those in ``keep``, which another owner
    still uses).  Returns {name: case name}.  ``shared`` (a dict, filled in): the
    names that went onto an entry that was already there -- not this owner's to
    remove later."""
    keep = set(keep)
    for name in remove:
        if name in functions and name not in keep:
            del functions[name]
    written = {}
    for name, entry in entries.items():
        caseName = userName(name, functions, entry)
        if caseName in functions:
            if shared is not None:
                shared[name] = caseName
        else:
            functions[caseName] = entry
        written[name] = caseName
    return written

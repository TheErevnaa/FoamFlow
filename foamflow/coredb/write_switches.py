# -*- coding: utf-8 -*-
"""R2-fix5 SW: reader/saver for numericalConditions/writeSwitches.

Four optional boolean leaves (all default true) that turn off blocks the
writers emit unconditionally: the auto fvConstraints limits (`autoLimits`) and
fvSolution's `relaxationFactors`, `fieldBounds` and `potentialFlow`. A project
saved before the element existed has none and reads as all-on, so its output
is unchanged.
"""
from foamflow.coredb import coredb

_LEAVES = ('autoLimits', 'relaxationFactors', 'fieldBounds', 'potentialFlow')
_BASE = '/numericalConditions/writeSwitches'


def isOn(db, leaf: str) -> bool:
    try:
        return str(db.getValue(f'{_BASE}/{leaf}')).strip().lower() not in ('false', '0', 'no', 'off')
    except (LookupError, ValueError, TypeError):
        return True


def blockXml(**leaves: bool) -> str:
    inner = ''.join(
        f'<{k}>{"true" if leaves.get(k, True) else "false"}</{k}>' for k in _LEAVES)
    return f'<writeSwitches xmlns="https://foamflow.org">{inner}</writeSwitches>'


def saveSwitches(**leaves: bool):
    """Store the given leaves (others keep their value, or true when new)."""
    db = coredb.CoreDB()
    current = {k: isOn(db, k) for k in _LEAVES}
    current.update(leaves)
    with coredb.CoreDB() as w:
        if w.exists(_BASE):
            for k in _LEAVES:
                if w.exists(f'{_BASE}/{k}'):
                    w.setValue(f'{_BASE}/{k}', 'true' if current[k] else 'false')
                else:
                    w.removeElement(_BASE)
                    w.addElementFromString('/numericalConditions', blockXml(**current))
                    break
        else:
            w.addElementFromString('/numericalConditions', blockXml(**current))


def queueSave(writer, label, **leaves: bool):
    """Queue the given leaves on a CoreDBWriter. An existing complete block is
    updated leaf by leaf; a missing one is created only when some switch is off
    (all-on is the default, so nothing needs storing)."""
    db = coredb.CoreDB()
    state = {k: isOn(db, k) for k in _LEAVES}
    state.update(leaves)
    if all(db.exists(f'{_BASE}/{k}') for k in _LEAVES):
        for k in leaves:
            writer.append(f'{_BASE}/{k}', 'true' if state[k] else 'false', label)
    elif not all(state.values()):
        if db.exists(_BASE):
            writer.removeElement(_BASE)
        writer.addElement('/numericalConditions', blockXml(**state), label)

# -*- coding: utf-8 -*-
"""OK of the force / point / surface / volume monitor dialogs, the page's Delete and a
row's Enabled box through the monitors operations (one code path for person and API:
the window calls the operation an API client calls; FF-0456 and the OPC census rows)."""
from __future__ import annotations

from foamflow.commands.monitors import rules


def save(kind: str, values: dict, base, is_new: bool, region=None):
    """``monitors.<kind>.create`` / ``.edit`` with the dialog's values; a refusal comes back as
    ``rules.Refused`` with the operation's message. Returns the stored configuration."""
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    params = {k: v for k, v in values.items() if k != 'region'}
    if kind == 'force':
        params['region'] = values.get('region')
    elif kind == 'point':
        params['region'] = region
    params['id'] = str(base.uuid)
    try:
        result = session().call(f'monitors.{kind}.{"create" if is_new else "edit"}', params)
    except CommandError as exc:
        raise rules.Refused(exc.message, exc.field or '', exc.code) from exc
    return rules.stored(kind, result['id'])


def remove(uuid) -> str:
    """The page's Delete (after its confirmation): ``monitors.remove``; returns its refusal ('' when removed)."""
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    try:
        session().call('monitors.remove', {'id': str(uuid), 'confirm': True})
    except CommandError as exc:
        return exc.message
    return ''


def set_enabled(uuid, on: bool) -> tuple:
    """A row's Enabled box: ``monitors.set_enabled``; (refusal or '', the stored state) as
    ``rules.set_enabled`` returns it."""
    from foamflow.commands import session
    from foamflow.commands.errors import CommandError
    try:
        out = session().call('monitors.set_enabled', {'id': str(uuid), 'enabled': bool(on)})
    except CommandError as exc:
        return exc.message, rules.is_enabled(uuid)
    return '', bool(out['enabled'])


__all__ = ['save', 'remove', 'set_enabled']

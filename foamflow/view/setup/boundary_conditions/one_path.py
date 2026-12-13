#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""One code path for the boundary dialogs: what a dialog's OK sends to the
operations an API client calls."""


def call(op, params):
    """``session().call(op, params, raw=True)``; a refusal becomes the
    ValueError whose text the dialog's box shows."""
    from foamflow.commands.boundary import window_save
    from foamflow.commands.errors import CommandError
    from foamflow.commands.session import session
    try:
        return session().call(op, params, raw=True)
    except CommandError as e:
        raise ValueError(window_save.refusal_text(e)) from e


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# The v13 value rule: a value OpenFOAM 13 runs with but whose physics breaks is accepted with a
# warning on the operation's result (``warnings``). The window shows the same texts after its OK:
# ``take_warnings`` answers (and clears) the warnings of the last call made here or through
# one_operation.call.
_LAST_WARNINGS = []
_call_without_warnings = call


def note_warnings(result) -> None:
    from .one_operation import warnings_text
    text = warnings_text(result)
    if text:
        _LAST_WARNINGS.append(text)


def take_warnings() -> str:
    out = '\n'.join(_LAST_WARNINGS)
    _LAST_WARNINGS.clear()
    return out


def call(op, params):      # noqa: F811
    result = _call_without_warnings(op, params)
    note_warnings(result)
    return result


call.__wrapped__ = _call_without_warnings

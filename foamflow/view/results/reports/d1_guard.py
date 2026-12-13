# -*- coding: utf-8 -*-
"""W4 D-1 for the Classic report dialogs: a compute that runs foamPostProcess
refuses while the solver runs on the open case.

The rule and its probe are the API's (``results_api._base.refuse_if_solver_running``
through ``results_api.reports.solver_running_refusal``); this module only wraps
each dialog's compute slot with it, at the end of the dialog module (S-OVR), so
no line of a dialog moves.  The wrapped slot stays a ``qasync.asyncSlot`` whose
``__wrapped__`` is an ``async def`` taking only ``self`` -- the shape the
dialogs' own slots have, which the A2 parity tests drive directly.
"""
from __future__ import annotations

import sys

import qasync

GUARDED = '_w4D1Guarded'


def _messageBox(cls):
    box = getattr(sys.modules.get(cls.__module__), 'AsyncMessageBox', None)
    if box is None:
        from widgets.async_message_box import AsyncMessageBox as box
    return box


def guardComputeSlot(cls, attr: str, opId: str) -> None:
    """Replace ``cls.<attr>`` (a qasync compute slot) by one that refuses first."""
    original = getattr(cls, attr)
    if getattr(original, GUARDED, False):
        return
    body = getattr(original, '__wrapped__', original)

    @qasync.asyncSlot()
    async def guarded(self, *_signalArgs):
        from foamflow.services.results_api.reports import solver_running_refusal
        message = solver_running_refusal(opId)
        if message:
            await _messageBox(cls)().warning(self, self.tr('Computing refused'), message)
            return None
        return await body(self)

    guarded.__name__ = attr
    setattr(guarded, GUARDED, True)
    setattr(cls, attr, guarded)

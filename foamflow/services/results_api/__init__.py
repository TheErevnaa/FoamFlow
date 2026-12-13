# -*- coding: utf-8 -*-
"""``WorkflowAPIFacade.results()`` -- the Results options API (Wave 4).

Qt-widget-free by contract (G-API, tests/test_w4_api_guard.py): nothing under
this package imports ``foamflow.view``, ``foamflow.app`` or
``PySide6.QtWidgets``.

Sub-APIs (context, reports, scaffolds, graphics, media, monitors, expressions,
plots) are registered by their owner packages in their own modules -- see
``_base`` for the mechanism and ``_ops.OP_TABLE`` for the frozen op table.
Shared contracts: ``types`` (§1), ``errors`` (§2.3), ``_tx`` (§2.4),
``_jobs`` (§2.5).
"""
from __future__ import annotations

from . import _ops, errors, types
from ._base import OptionsAPI, SubAPI, registry
from ._jobs import Job, start_job
from ._tx import transaction
from .errors import *  # noqa: F401,F403  (the frozen taxonomy is part of the API surface)
from .types import ApiContext


class ResultsOptionsAPI(OptionsAPI):
    """``facade.results()``: ``.context``, ``.reports``, ``.scaffolds``,
    ``.graphics``, ``.media``, ``.monitors``, ``.expressions``, ``.plots``."""

    FACADE = _ops.RESULTS


def results() -> ResultsOptionsAPI:
    """A results API bound to the case open now (``ctx`` None when none is)."""
    return ResultsOptionsAPI.bind()


__all__ = ['ResultsOptionsAPI', 'results', 'ApiContext', 'SubAPI', 'Job', 'start_job',
           'transaction', 'registry', 'errors', 'types'] + list(errors.__all__)

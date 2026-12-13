# -*- coding: utf-8 -*-
"""``WorkflowAPIFacade.setup_options()`` -- the Setup options API (Wave 4).

Sub-APIs ``fields`` (owner SETUP, API_CONTRACTS §12.1) and
``boundary_expressions`` (owner BC, §12.2) register in their own modules
(``foamflow/services/setup_api/<name>.py`` binding ``SUBAPI``), exactly as the
results sub-APIs do (``foamflow.services.results_api._base``).  Types, errors,
transactions and jobs are the shared ones in ``foamflow.services.results_api``.
"""
from __future__ import annotations

from foamflow.services.results_api import _ops
from foamflow.services.results_api._base import OptionsAPI


class SetupOptionsAPI(OptionsAPI):
    """``facade.setup_options()``: ``.fields``, ``.boundary_expressions``."""

    FACADE = _ops.SETUP


def setup_options() -> SetupOptionsAPI:
    return SetupOptionsAPI.bind()


__all__ = ['SetupOptionsAPI', 'setup_options']

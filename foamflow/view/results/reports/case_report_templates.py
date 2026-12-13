#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""WP-E: saved case-report templates ("Save these choices as a template").

A template is the set of choices on the Case report page (title block,
sections, format, paper, folder, file name, Images, Open when done).  The
mockup says a saved template "is offered for every case", so the store is a
user-level JSON file next to the FoamFlow settings, never a file in the case.

S6A (S6-1): the store moved, unchanged, to
``foamflow/commands/results_reports/templates.py`` so the
``results.reports.case_report_template_*`` operations reach it without the
window; the names stay importable here.
"""
from __future__ import annotations

from foamflow.commands.results_reports.templates import (  # noqa: F401
    FILE_NAME, KEYS, TemplateStore, defaultStorePath, logger)

__all__ = ['FILE_NAME', 'KEYS', 'TemplateStore', 'defaultStorePath']

# -*- coding: utf-8 -*-
"""WP-E: saved case-report templates ("Save these choices as a template").

Moved, unchanged, from ``foamflow/view/results/reports/case_report_templates.py``
(which imports it back) so the ``results.reports.case_report_template_*``
operations reach the store without the window.

A template is the set of choices on the Case report page (title block,
sections, format, paper, folder, file name, Images, Open when done).  The
mockup says a saved template "is offered for every case", so the store is a
user-level JSON file next to the FoamFlow settings, never a file in the case.
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)

FILE_NAME = 'report_templates.json'
KEYS = ('title', 'author', 'org', 'notes', 'sections', 'format', 'paper', 'folder', 'name',
        'media', 'open')


def defaultStorePath() -> Path:
    """``<settings>/report_templates.json``; ``~/.FoamFlow`` when AppSettings is not set up."""
    try:
        from foamflow.coredb.app_settings import AppSettings
        return Path(AppSettings.settingsPath()) / FILE_NAME
    except Exception:
        return Path.home() / '.FoamFlow' / FILE_NAME


class TemplateStore:
    """``{name: choices}`` persisted as one JSON object, written atomically."""

    def __init__(self, path=None):
        self._path = Path(path) if path is not None else None

    def path(self) -> Path:
        return self._path if self._path is not None else defaultStorePath()

    def _load(self) -> dict:
        try:
            data = json.loads(self.path().read_text(encoding='utf-8'))
        except FileNotFoundError:
            return {}
        except (OSError, ValueError) as ex:
            logger.warning('report templates unreadable (%s): %s', self.path(), ex)
            return {}
        return data if isinstance(data, dict) else {}

    def names(self) -> list:
        return sorted(self._load(), key=str.lower)

    def choices(self, name) -> dict | None:
        value = self._load().get(name)
        return dict(value) if isinstance(value, dict) else None

    def save(self, name, choices) -> Path:
        name = str(name).strip()
        if not name:
            raise ValueError('a template needs a name')
        data = self._load()
        data[name] = {k: choices[k] for k in KEYS if k in choices}
        path = self.path()
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix('.json.tmp')
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')
        os.replace(tmp, path)
        return path

    def remove(self, name) -> None:
        data = self._load()
        if data.pop(name, None) is not None:
            path = self.path()
            tmp = path.with_suffix('.json.tmp')
            tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding='utf-8')
            os.replace(tmp, path)

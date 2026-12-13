"""D-P3: the DPM dialog's Diagnostics preview, built from the real writers.

S1-6 part C: the preview is the command ``models.dpm.preview``
(foamflow/commands/models/dpm.py); the writers, the rolled-back transaction
and the rendering moved there. The names below stay for the callers that
import them from here.
"""
from __future__ import annotations

from foamflow.commands.models.dpm import (                  # noqa: F401 -- re-exported
    _render, _writers_for as _writersFor, preview_text as previewText)

V13_FRAMEWORK = 'v13Lagrangian'


def _isV13(cloud) -> bool:
    return getattr(cloud, 'framework', '') == V13_FRAMEWORK

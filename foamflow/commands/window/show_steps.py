"""View > Show steps made by a connected program: the one place the choice is kept
(planning/MCP_SHOW_STEPS_PLAN_2026-12-20.md section 3.1).

The seconds each step made over the local API is held on screen: 0 = off, 0.25-10 in steps of 0.25,
default 1. The window code changes no store itself (tests/test_app_cmd_ver_claims.py): the View menu
runs ``window.show_steps`` when the window is the attached project window, and calls :func:`apply`
directly otherwise; both end here. The operation needs no window: the value lives in the settings file
and the show-steps controller reads it live, so a change applies from the next step.
"""
from __future__ import annotations

PRESETS = (0.25, 0.5, 1.0, 2.0, 3.0, 5.0, 10.0)


def _settings():
    from foamflow.coredb import app_settings
    return app_settings


def answer() -> dict:
    s = _settings()
    seconds = float(s.AppSettings.getShowSteps())
    return {'seconds': seconds, 'on': seconds > 0, 'min': s.SHOW_STEPS_MIN, 'max': s.SHOW_STEPS_MAX,
            'step': s.SHOW_STEPS_STEP, 'default': s.SHOW_STEPS_DEFAULT}


def apply(seconds) -> dict:
    """Keep ``seconds`` in the settings file (validated) and answer the setting."""
    s = _settings()
    if not s.showStepsSecondsValid(seconds):
        from foamflow.commands.errors import FieldError, ValidationFailed
        text = f'seconds must be 0 (off) or 0.25-10 in steps of 0.25; {seconds!r} was given'
        raise ValidationFailed(text, errors=[FieldError('seconds', 'schema_refused', text,
                                                        reason='invalid_value')])
    s.AppSettings.setShowSteps(float(seconds))
    return answer()


def show_steps(seconds=None) -> dict:
    """``window.show_steps``: read the hold (no argument) or set it."""
    if seconds is None:
        return answer()
    return apply(seconds)

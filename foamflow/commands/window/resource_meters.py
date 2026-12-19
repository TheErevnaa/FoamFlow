"""View > Show resource usage: the one place the choice is kept (1.1.3 title-bar meters).

The window code changes no store itself (tests/test_app_cmd_ver_claims.py): the menu action runs
``window.resource_usage`` with ``shown`` when the window is the attached project window, and calls
:func:`show` directly otherwise; both end here.
"""
from __future__ import annotations


def show(window, shown: bool) -> None:
    """Show or hide the meters of ``window`` and remember the choice in the settings file."""
    from foamflow.coredb.app_settings import AppSettings
    getter = getattr(window, 'resourceMeters', None)
    meters = getter() if callable(getter) else None
    if meters is not None:
        meters.setVisible(bool(shown))
    action = getattr(window, '_resourceAction', None)
    if action is not None and action.isChecked() != bool(shown):
        action.blockSignals(True)
        action.setChecked(bool(shown))
        action.blockSignals(False)
    AppSettings.setResourceMeters(bool(shown))


def resource_usage(host, shown=None) -> dict:
    """``window.resource_usage``: the meters of the host's window as shown; ``shown`` ticks
    View > Show resource usage (bound as ``WindowCommandHost.resource_usage``)."""
    window = host._window()
    getter = getattr(window, 'resourceMeters', None)
    meters = getter() if callable(getter) else None
    if meters is None:
        from foamflow.commands.errors import PreconditionFailed
        raise PreconditionFailed('this window does not show the CPU and RAM use', reason='no_meters')
    if shown is not None:
        show(window, bool(shown))
    return {'shown': not meters.isHidden(), **meters.readout()}

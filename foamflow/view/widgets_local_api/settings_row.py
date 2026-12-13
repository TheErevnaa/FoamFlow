# -*- coding: utf-8 -*-
"""The Settings switch for the local API: one check box, off by default.

Ticking it stores ``AppSettings.setLocalApiEnabled(True)`` (the API then
starts with every window) and starts the API in this window
(``launch.switch(True)``); clearing it stores False and stops it. A line under
the switch says what happened (listening on which endpoint, or why not).

Self-contained: give it to any settings page with ``layout.addWidget(
LocalApiSettingsRow(parent))``. The settings store and the switch are
parameters so the row can be tested without a window. Imports no web library.
"""
from __future__ import annotations

from typing import Callable, Optional

from PySide6.QtWidgets import QCheckBox, QLabel, QVBoxLayout, QWidget

TITLE = 'Local API for programs on this PC'
HELP = ('Lets a trusted program on this PC drive this window over 127.0.0.1. '
        'Off by default. Other computers cannot reach it.')


def _get_setting() -> bool:
    try:
        from foamflow.coredb.app_settings import AppSettings
        return AppSettings.getLocalApiEnabled()
    except Exception:                                        # noqa: BLE001 - unreadable settings: off
        return False


def _set_setting(on: bool) -> None:
    from foamflow.coredb.app_settings import AppSettings
    AppSettings.setLocalApiEnabled(bool(on))


def _switch(on: bool):
    from foamflow.local_api import launch
    return launch.switch(bool(on))


class LocalApiSettingsRow(QWidget):
    def __init__(self, parent: Optional[QWidget] = None, *, get_setting: Callable[[], bool] = _get_setting,
                 set_setting: Callable[[bool], None] = _set_setting, switch: Callable = _switch):
        super().__init__(parent)
        self.setObjectName('localApi.settingsRow')
        self._set_setting = set_setting
        self._switch = switch
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.check = QCheckBox(TITLE)
        self.check.setObjectName('localApi.settingsRow.switch')
        self.check.setToolTip(HELP)
        self.note = QLabel(HELP)
        self.note.setObjectName('localApi.settingsRow.note')
        self.note.setWordWrap(True)
        layout.addWidget(self.check)
        layout.addWidget(self.note)
        try:
            on = bool(get_setting())
        except Exception:                                    # noqa: BLE001
            on = False
        self.check.setChecked(on)
        self.check.toggled.connect(self._toggled)

    def _toggled(self, on: bool) -> None:
        try:
            self._set_setting(on)
        except Exception as error:                           # noqa: BLE001
            self.note.setText(f'The setting could not be saved ({type(error).__name__}).')
            return
        try:
            api = self._switch(on)
        except Exception as error:                           # noqa: BLE001
            self.note.setText(f'The local API could not be switched ({type(error).__name__}).')
            return
        self.note.setText(self.describe(on, api))

    @staticmethod
    def describe(on: bool, api) -> str:
        if not on:
            return 'Off. Programs on this PC cannot reach this window.'
        if api is None:
            return 'On. It starts with the next window.'
        if getattr(api, 'active', False):
            return f'On, listening on {api.endpoint} (this PC only).'
        problem = getattr(api, 'problem', '')
        return f'On, but not listening: {problem}' if problem else 'On.'


__all__ = ['LocalApiSettingsRow', 'TITLE']

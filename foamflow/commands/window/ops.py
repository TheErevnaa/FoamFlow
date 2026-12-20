# -*- coding: utf-8 -*-
"""Operations of the family ``window`` (work package S5-6 part B3): the main
window's own controls. Each runs on the open window
(``view/main_window/window_host.py``, the ``project_window`` part of
``commands.shell.host``); no window: ``precondition_failed`` (``no_window``)."""
from __future__ import annotations

from ..operations import Operation, Param
from ..shell import host

FAMILY = 'window'
PART = 'project_window'

PAGES = (
    'MENU_SETUP_GENERAL', 'MENU_SETUP_MODELS', 'MENU_SETUP_MATERIALS', 'MENU_SETUP_CELL_ZONE_CONDITIONS',
    'MENU_SETUP_BOUNDARY_CONDITIONS', 'MENU_SETUP_MULTI_REGION_COUPLING', 'MENU_SETUP_DYNAMIC_MESH',
    'MENU_SETUP_REFERENCE_VALUES',
    'MENU_SOLUTION_NUMERICAL_CONDITIONS', 'MENU_SOLUTION_MONITORS', 'MENU_SOLUTION_FUNCTION_OBJECTS',
    'MENU_SOLUTION_EXPRESSIONS', 'MENU_SOLUTION_INITIALIZATION', 'MENU_SOLUTION_RUN_CONDITIONS',
    'MENU_SOLUTION_RUN',
    'MENU_RESULTS_SCAFFOLDS', 'MENU_RESULTS_GRAPHICS', 'MENU_RESULTS_SCENES', 'MENU_RESULTS_IMAGES',
    'MENU_RESULTS_REPORTS', 'MENU_RESULTS_PLOTS', 'MENU_RESULTS_DISPLAY_STATES', 'MENU_RESULTS_VIEW_SETTINGS',
    'MENU_RESULTS_ANIMATIONS',
)
THEMES = ('system', 'light', 'dark')

_STARTED = {'type': 'object', 'required': ['started', 'action'], 'properties': {
    'started': {'type': 'boolean'}, 'action': {'type': 'string'}}}
_STATUS = {'type': 'object', 'required': ['state', 'action', 'reason', 'path'], 'properties': {
    'state': {'type': 'string', 'enum': ['idle', 'running', 'switching', 'opened', 'created', 'closed', 'stopped', 'saved', 'failed']},
    'action': {'type': ['string', 'null'], 'enum': [None, 'open', 'close', 'new', 'save', 'save_as', 'save_copy']},
    'reason': {'type': 'string'}, 'path': {'type': ['string', 'null']}, 'message': {'type': 'string'}}}
_PAGE = {'type': 'object', 'required': ['page'], 'properties': {
    'page': {'type': ['string', 'null'], 'enum': [None, *PAGES]}}}
_PAGES = {'type': 'object', 'required': ['pages', 'current'], 'properties': {
    'pages': {'type': 'array', 'items': {'type': 'object', 'required': ['page', 'text', 'enabled', 'visible'],
                                         'properties': {'page': {'type': 'string', 'enum': list(PAGES)},
                                                        'text': {'type': 'string'},
                                                        'enabled': {'type': 'boolean'},
                                                        'visible': {'type': 'boolean'}}}},
    'current': {'type': ['string', 'null']}}}
_OPENED = {'type': 'object', 'required': ['page', 'requested'], 'properties': {
    'page': {'type': 'string', 'enum': list(PAGES)}, 'requested': {'type': 'boolean'}}}
_FILTER = {'type': 'object', 'required': ['text', 'visible_pages'], 'properties': {
    'text': {'type': 'string'}, 'visible_pages': {'type': 'array', 'items': {'type': 'string'}}}}
_TERMINAL = {'type': 'object', 'required': ['path', 'started'], 'properties': {
    'path': {'type': 'string'}, 'started': {'type': 'boolean'}}}
_THEME = {'type': 'object', 'required': ['theme', 'resolved', 'host'], 'properties': {
    'theme': {'type': 'string', 'enum': list(THEMES)}, 'resolved': {'type': 'string'}, 'host': {'type': ['string', 'null'], 'enum': ['light', 'dark', None]}}}

_CHOICES = Param('choices', 'object', required=False, default=None, nullable=True,
                 schema={'oneOf': [{'type': 'object', 'properties': {
                     'multiphase_model': {'type': 'string'},
                     'gravity': {'type': 'array', 'items': {'type': ['string', 'number']}},
                     'species': {'type': 'boolean'}}}, {'type': 'null'}]},
                 description="the case wizard's choices (case_wizard.choices.*); its defaults when omitted")
_SWITCH_ERRORS = ('precondition_failed', 'busy', 'not_found', 'validation_failed')


def _call(method):
    def fn(**kwargs):
        return host.call(PART, method, **kwargs)
    fn.__name__ = method
    return fn


def _confirmed(method):
    """A destructive project switch: ``confirm`` (checked by the session) is the
    consent to drop unsaved changes, so the window is told to discard them
    (decision 17: one confirm pattern, no second consent parameter)."""
    def fn(**kwargs):
        return host.call(PART, method, discard_unsaved=True, **kwargs)
    fn.__name__ = method
    return fn


def operations() -> list:
    common = dict(needs_case=False, errors=('precondition_failed',))
    return [
        Operation('window.project.status', FAMILY, _call('status'), (), result='object', result_schema=_STATUS,
                  **common, description='the outcome of the last project action a command started (switching: '
                  'the close succeeded and the window reopens; opened, created, closed: the window has loaded the project it switched to; stopped: the close or the recovery question '
                  'stopped it; opened with reason mesh_only: only the mesh of the project was loaded, into a new temporary project; saved; failed: reason not_opened when the window fell back to a temporary project); message: the error text the action showed in the status bar instead of a box, when it had one'),
        Operation('window.project.open', FAMILY, _confirmed('project_open'),
                  (Param('path', 'string', kind='path', description='the project folder (or a folder inside it)'),
                   Param('restore', 'boolean', required=False, default=False,
                         description='the recovery question: restore the autosaved or backup copy')),
                  result='object', result_schema=_STARTED, errors=_SWITCH_ERRORS, needs_case=False,
                  reads=False, destructive=True, plan_op='app.state',
                  description='File > Open Project (and Open Recent): the open project closes and the given one '
                  'opens in this window; refused while a batch runs; confirm=true drops unsaved changes. Returns {started}; window.project.status '
                  'has the outcome', source='view.main_window.main_window.MainWindow._openProject'),
        Operation('window.project.close', FAMILY, _confirmed('project_close'), (),
                  result='object', result_schema=_STARTED, errors=_SWITCH_ERRORS, needs_case=False,
                  reads=False, destructive=True, plan_op='app.state',
                  description='File > Close Project (the window returns to a new temporary project); confirm=true drops unsaved changes',
                  source='view.main_window.main_window.MainWindow._closeProjectActionHandler'),
        Operation('window.project.new', FAMILY, _confirmed('project_new'),
                  (Param('path', 'string', kind='path_out', description='the new project folder (must not exist)'),
                   _CHOICES),
                  result='object', result_schema=_STARTED, errors=_SWITCH_ERRORS, needs_case=False,
                  reads=False, destructive=True, plan_op='app.state',
                  description='File > New Project: the case wizard with the folder and choices given; the open '
                  'project closes (confirm=true drops unsaved changes) and the new one opens', source='view.main_window.main_window.MainWindow._newProject'),
        Operation('window.project.save', FAMILY, _call('project_save'), (), result='object',
                  result_schema=_STARTED, errors=('precondition_failed', 'busy'), needs_case=False, writes=True,
                  description='File > Save: the current page, then the project (a temporary project: refused, '
                  'use window.project.save_as)', source='view.main_window.main_window.MainWindow._save'),
        Operation('window.project.save_as', FAMILY, _call('project_save_as'),
                  (Param('location', 'string', kind='path', description='the folder the project goes into'),
                   Param('name', 'string', description='the project name (the folder is name + .foamflow)')),
                  result='object', result_schema=_STARTED, errors=_SWITCH_ERRORS, needs_case=False, writes=True,
                  description='File > Save Project As: the project (with results) saved under a new folder, '
                  'which the window then works in',
                  source='view.main_window.main_window.MainWindow._saveProjectAsAction'),
        Operation('window.project.save_copy', FAMILY, _call('project_save_copy'),
                  (Param('path', 'string', kind='path_out', description='the folder of the copy'),),
                  result='object', result_schema=_STARTED, errors=_SWITCH_ERRORS, needs_case=False, writes=True,
                  description='File > Save As: configuration and mesh copied to a new project folder (results '
                  'are not copied); refused while a solver or batch runs',
                  source='view.main_window.main_window.MainWindow._saveAsDirectorySelected'),
        Operation('window.page.list', FAMILY, _call('pages'), (), result='object', result_schema=_PAGES, **common,
                  description='the Outline pages: text, enabled (a page that needs a mesh is disabled without '
                  'one), visible (the filter), and the current page'),
        Operation('window.page.current', FAMILY, _call('page_current'), (), result='object', result_schema=_PAGE,
                  **common, description='the page the Outline shows'),
        Operation('window.page.open', FAMILY, _call('page_open'),
                  (Param('page', 'string', choices=PAGES, description='an Outline page'),),
                  result='object', result_schema=_OPENED, needs_case=False,
                  errors=('precondition_failed', 'validation_failed'),
                  description="the Outline's click on a page (the current page saves first; a refused save "
                  'keeps it, as on a click)', source='view.main_window.navigator_view.NavigatorView.setCurrentMenu'),
        Operation('window.outline.filter', FAMILY, _call('outline_filter'),
                  (Param('text', 'string', required=False, default='', description='the filter text; empty shows all'),),
                  result='object', result_schema=_FILTER, needs_case=False,
                  errors=('precondition_failed', 'validation_failed'),
                  description="the Outline's filter box"),
        Operation('window.terminal.open', FAMILY, _call('terminal_open'), (), result='object',
                  result_schema=_TERMINAL, **common,
                  description='View > Terminal: a terminal in the case folder with the OpenFOAM environment',
                  source='view.main_window.main_window.MainWindow._actionTerminalTriggered'),
        Operation('window.theme.get', FAMILY, _call('theme_get'), (), result='object', result_schema=_THEME,
                  **common, description='Settings > Theme: the configured theme, what it resolves to, and host: the theme Erevnaa_AI set for this run (light / dark; null: not hosted), which wins over the configured one'),
        Operation('window.theme.set', FAMILY, _call('theme_set'),
                  (Param('theme', 'string', choices=THEMES, description='system, light or dark'),),
                  result='object', result_schema=_THEME, needs_case=False, writes=True,   # the settings file
                  errors=('precondition_failed', 'validation_failed'),
                  description='Settings > Theme: follow the system, light or dark (kept in the settings file; ends following the Erevnaa_AI host theme for this run)'),
    ]


# R11.9 FF-0986 (2026-12-13; module tail, FF-H712): window.project.open answers the mesh-recovery question
# "Load the mesh only?" (view/main_window/window_host.py, the FF-0986 block).
import dataclasses as _dataclasses  # noqa: E402

LOAD_MESH_ONLY = Param('load_mesh_only', 'boolean', required=False, default=False,
                       description='"Load the mesh only?", asked when the project cannot be opened (saved by an '
                       'older, incompatible FoamFlow) but its mesh is on disk: true loads the mesh into a new '
                       'temporary project (status opened, reason mesh_only; the original is left untouched); '
                       'false, the default, does not (status failed, reason mesh_only_declined)')
_operationsWithoutMeshOnly = operations


def operations() -> list:
    return [_dataclasses.replace(op, params=(*op.params, LOAD_MESH_ONLY)) if op.id == 'window.project.open' else op
            for op in _operationsWithoutMeshOnly()]


operations.__wrapped__ = _operationsWithoutMeshOnly


# The CPU and RAM meters (2026-12-19; module tail, FF-H712): window.resource_usage reads the title-bar meters
# (view/main_window/resource_meters.py) and ticks View > Show resource usage.
_RESOURCE_READING = {'type': ['object', 'null'], 'properties': {
    'source': {'type': 'string', 'enum': ['wsl', 'wsl_off', 'computer']},
    'cpu': {'type': ['number', 'null']}, 'ram': {'type': ['number', 'null']},
    'ram_used': {'type': 'integer'}, 'ram_total': {'type': 'integer'}, 'cores': {'type': 'integer'},
    'inside': {'type': 'boolean'}, 'distribution': {'type': 'string'}, 'process': {'type': 'integer'},
    'free': {'type': 'integer'}, 'short': {'type': 'boolean'}, 'running': {'type': 'boolean'}}}
_RESOURCE_USAGE = {'type': 'object', 'required': ['shown', 'text', 'level', 'bars', 'fits', 'tooltip', 'reading'],
                   'properties': {
                       'shown': {'type': 'boolean'}, 'text': {'type': 'string'},
                       'level': {'type': 'string', 'enum': ['normal', 'amber', 'red']},
                       'bars': {'type': 'boolean'}, 'fits': {'type': 'boolean'}, 'tooltip': {'type': 'string'},
                       'reading': _RESOURCE_READING}}
RESOURCE_USAGE = Operation(
    'window.resource_usage', FAMILY, _call('resource_usage'),
    (Param('shown', 'boolean', required=False, default=None, nullable=True,
           description='View > Show resource usage: true shows the meters, false hides them (remembered); '
           'omitted leaves them as they are'),),
    result='object', result_schema=_RESOURCE_USAGE, needs_case=False,
    errors=('precondition_failed', 'validation_failed'),
    description='the CPU and RAM meters left of the window buttons: whether they are shown, their text, level '
    '(normal; amber when less than 10 % of the RAM is free; red at 95 % RAM), bars and fits (a narrow window '
    'drops the bars, then the meters), the tooltip and the reading behind them. reading.source is wsl, wsl_off or '
    'computer, the place the solver runs in (Settings > Solver Environment); inside says WSL was read from '
    'inside, as it is while a FoamFlow job runs (running)',
    source='view.main_window.resource_meters.ResourceMeters')
_operationsWithoutResourceUsage = operations


def operations() -> list:   # noqa: F811
    return [*_operationsWithoutResourceUsage(), RESOURCE_USAGE]


operations.__wrapped__ = _operationsWithoutResourceUsage


# Show the steps a connected program makes (2026-12-20; module tail, FF-H712): window.show_steps reads or sets
# the seconds each step made over the local API is held on screen (View > Show steps made by a connected program;
# body: commands/window/show_steps.py). Needs no window: the value lives in the settings file.
def _showSteps(seconds=None):
    from .show_steps import show_steps
    return show_steps(seconds=seconds)


_showSteps.__name__ = 'show_steps'
_SHOW_STEPS = {'type': 'object', 'required': ['seconds', 'on', 'min', 'max', 'step', 'default'], 'properties': {
    'seconds': {'type': 'number'}, 'on': {'type': 'boolean'}, 'min': {'type': 'number'},
    'max': {'type': 'number'}, 'step': {'type': 'number'}, 'default': {'type': 'number'}}}
SHOW_STEPS = Operation(
    'window.show_steps', FAMILY, _showSteps,
    (Param('seconds', 'number', required=False, default=None, nullable=True,
           description='the seconds each step a connected program makes is held on screen: 0 turns the show '
           'off, else 0.25-10 in steps of 0.25 (kept in the settings file; applies from the next step); '
           'omitted reads the setting'),),
    result='object', result_schema=_SHOW_STEPS, needs_case=False,
    errors=('validation_failed',),
    description='View > Show steps made by a connected program: while a program drives the window over the local '
    'API, each page it changes opens, each field is shown and its value entered visibly, and the step is held '
    'for the set seconds (default 1; 0 = off). Steps a person makes are never held. A minimised standalone '
    'window shows and holds nothing',
    source='view.main_window.show_steps.menu')
_operationsWithoutShowSteps = operations


def operations() -> list:   # noqa: F811
    return [*_operationsWithoutShowSteps(), SHOW_STEPS]


operations.__wrapped__ = _operationsWithoutShowSteps

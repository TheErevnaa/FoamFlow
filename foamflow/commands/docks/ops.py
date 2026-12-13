# -*- coding: utf-8 -*-
"""The docks operations (see the package docstring)."""
from __future__ import annotations

from ..shell import kit
from ..shell.kit import Param, live

PANES = ('A', 'B')
WINDOW_MAX = 1000000          # the Last N box's range: 2 .. 1 000 000 (0: the whole run)


# --------------------------------------------------------------------------- checks
def _window(last):
    if last != 0 and not 2 <= last <= WINDOW_MAX:
        raise kit.bad('last', 'out_of_range', f'0 (the whole run) or 2 to {WINDOW_MAX}')
    return None


def _name(name, hidden):
    if not name.strip():
        raise kit.bad('name', 'empty', 'a field name is required')
    return None


def _view(pane, view):
    if not view.strip():
        raise kit.bad('view', 'empty', 'an output view name is required (docks.output.state.views)')
    return None


def _item(item):
    if not item.strip():
        raise kit.bad('item', 'empty', 'an Arrange menu item is required (docks.output.state.arrange)')
    return None


def _index(index, **rest):
    if index < 0:
        raise kit.bad('index', 'out_of_range', 'an index is not negative')
    return None


def _optional_index(index=None):
    if index is not None and index < 0:
        raise kit.bad('index', 'out_of_range', 'an index is not negative')
    return None


def _n(n):
    if n < 1:
        raise kit.bad('n', 'out_of_range', 'the first chart is 1')
    return None


def _export(path, index=None):
    out = {'path': str(kit.output_path(path, 'path'))}
    if index is not None:
        _index(index)
        out['index'] = index
    return out


# --------------------------------------------------------------------------- operations
def _flag(name, desc):
    return Param(name, 'boolean', description=desc)


def _idx(desc='the chart\'s place in docks.charts.list'):
    return Param('index', 'integer', description=desc)


def _path():
    return Param('path', 'string', kind='path_out', description='absolute path of the CSV file to write')


def operations() -> list:
    r, o = 'residuals', 'output'
    nd = ('precondition_failed',)
    return [
        # Residuals
        live('docks.residuals.state', r, 'state',
             description='The Residuals chart: log axis, window (0: whole run, N: last N), hidden fields, the '
                         'fields with data, the 1e-5 convergence line, the x axis (iteration or time).'),
        live('docks.residuals.data', r, 'data',
             description='The residuals as plotted: x and one list per field (NaN and infinities are null).'),
        live('docks.residuals.log_axis.set', r, 'setLogAxis', [_flag('on', 'logarithmic y axis')],
             description='The Log button (the shell\'s pane is always logarithmic).'),
        live('docks.residuals.window.set', r, 'setWindow', [
            Param('last', 'integer', description=f'0: the whole run; 2..{WINDOW_MAX}: the last N iterations')],
            check=_window, description='Whole run / Last N (the shell\'s span: Whole run / Last 50).'),
        live('docks.residuals.field.set', r, 'setFieldHidden', [
            Param('name', 'string', description='a field of docks.residuals.state.fields'),
            _flag('hidden', 'hide its line')],
            check=_name, description='A field chip: show or hide one residual line.'),
        live('docks.residuals.converge.set', r, 'setConverge', [_flag('on', 'draw the 1e-5 line')],
             description='The 1e-5 convergence line (drawn in the shell\'s pane).'),
        # Output area
        live('docks.output.state', o, 'state', errors=nd,
             description='The output area: arrangement, placement, minimised, the view in each pane, the '
                         'output views, the Arrange menu items (checked, enabled).'),
        live('docks.output.minimise', o, 'minimise', errors=nd, description='The strip\'s minimise button.'),
        live('docks.output.restore', o, 'restore', errors=nd, description='Restore a minimised output area.'),
        live('docks.output.pane.set', o, 'setPane', [
            Param('pane', 'string', choices=PANES, description='the pane of a split or tiled output area (A or B)'), Param('view', 'string', description='an output view name '
                                                                                      '(docks.output.state.views)')],
            check=_view, errors=nd,
            description='A pane picker: show this view in the pane (swaps with the other pane when it was '
                        'there).'),
        live('docks.output.arrange', o, 'arrange', [Param('item', 'string', description='the item\'s text')],
             check=_item, errors=nd + ('not_found',),
             description='An item of the Arrange menu (tabs, split, tiles; under the model, down the right '
                         'side, floating; minimised; open when a run starts).'),
        # Chart cards
        live('docks.charts.list', o, 'charts', result='array', errors=nd,
             description='The charts of the output area: index, chart (the widgets.chart id), title, x label, '
                         'series, latest values, hidden (a hidden card in Tiles).'),
        live('docks.charts.data', o, 'chartData', [_idx()], check=_index, errors=nd,
             description='One chart\'s series (NaN and infinities are null).'),
        live('docks.charts.card.set', o, 'setCardVisible', [_idx(), _flag('visible', 'show the card')],
             check=_index, errors=nd, description='Hide a card (its x) or show it again.'),
        live('docks.charts.activate', o, 'activate', [_idx()], check=_index, errors=nd,
             description='A click on a card: the chart viewer opens on it.'),
        live('docks.charts.pop_out', o, 'popOutChart', [_idx()], check=_index, errors=nd,
             description='Open as tab: bring the chart\'s own dock to the front.'),
        live('docks.charts.export', o, 'exportChart', [_idx(), _path()], check=_export, errors=nd,
             description='Export data: the chart\'s data to a CSV file (reason no_data when it has none).'),
        # Chart viewer
        live('docks.viewer.state', o, 'viewerState', errors=nd,
             description='The chart viewer: open, current chart, charts, compared (indexes), overlay.'),
        live('docks.viewer.open', o, 'openViewer', [
            Param('index', 'integer', required=False, nullable=True, description='null: the last chart shown')],
            check=_optional_index, errors=nd, description='Open the chart viewer.'),
        live('docks.viewer.close', o, 'closeViewer', errors=nd, description='Close the chart viewer (Esc).'),
        live('docks.viewer.step', o, 'step', [Param('delta', 'integer', description='-1 previous, 1 next')],
             errors=nd, description='Previous / next chart (wraps round; Left / Right).'),
        live('docks.viewer.jump', o, 'jump', [Param('n', 'integer', description='1-based')], check=_n,
             errors=nd, description='Jump to chart n (the keys 1-9).'),
        live('docks.viewer.select', o, 'select', [_idx('0-based chart index')], check=_index, errors=nd,
             description='A click on a filmstrip or stage card: make it the current chart.'),
        live('docks.viewer.compare.toggle', o, 'toggleCompare', [
            Param('index', 'integer', required=False, nullable=True, description='null: the current chart')],
            check=_optional_index, errors=nd,
            description='+ Compare (C; Ctrl+click a filmstrip card): add or remove a chart (at most 4; '
                        'reason compare_full).'),
        live('docks.viewer.compare.clear', o, 'clearCompare', errors=nd,
             description='Clear: remove every chart from the comparison.'),
        live('docks.viewer.overlay.toggle', o, 'toggleOverlay', errors=nd,
             description='Overlay (O): draw the compared charts on one set of axes (reason cannot_overlay '
                         'unless two or more are compared with the same x axis).'),
        live('docks.viewer.pop_out', o, 'popOutViewer', errors=nd,
             description='Pop out: bring the current chart\'s own dock to the front.'),
        live('docks.viewer.export', o, 'exportViewer', [_path()], check=_export, errors=nd,
             description='Export Data: the current chart\'s data to a CSV file.'),
    ]

# -*- coding: utf-8 -*-
"""The operations of the shared widgets (see the package docstring)."""
from __future__ import annotations

from ..operations import Operation, Param
from ..shell import kit
from ..shell.kit import live
from . import function_rules

FAMILY = 'widgets'
CHART_PART = 'chart_widgets'          # foamflow/view/widgets/chart_wigdet.py ChartWidgetsCommandHost
NOTICE_PART = 'error_notice'          # foamflow/view/widgets/error_notice.py ErrorNoticeCommandHost

AXES = ('x', 'y')
LEGEND_POSITIONS = ('top-left', 'top-right', 'bottom-left', 'bottom-right')   # chart_wigdet.LEGEND_CORNERS
LEGEND_ORIENTATIONS = ('vertical', 'horizontal')
LINE_STYLES = ('solid', 'dash', 'dot', 'dashdot')                            # chart_wigdet.LINE_STYLES
MARKERS = ('none', 'circle', 'square', 'triangle', 'diamond', 'plus')         # chart_wigdet.MARKERS
FOCUS = ('axis-x', 'axis-y', 'curve', 'legend')

_FUNC = {'type': 'object', 'required': ['type'],
         'properties': {'type': {'type': 'string'}, 'params': {'type': 'object'},
                        'table': {'type': 'array', 'items': {'type': 'array', 'items': {'type': 'string'}}},
                        'children': {'type': 'object'}}}


# --------------------------------------------------------------------------- checks
def _chart_id(chart):
    if isinstance(chart, bool) or not isinstance(chart, int) or chart < 1:
        raise kit.bad('chart', 'wrong_type', 'a chart id (1 or more, from widgets.chart.list)')


def _chart(chart, **_):
    _chart_id(chart)
    return None


def _axis(chart, axis, label=None, automatic=False, lo=None, hi=None):
    _chart_id(chart)
    if label is None and not automatic and lo is None and hi is None:
        raise kit.bad('label', 'empty', 'give label, automatic or lo and hi')
    if automatic and (lo is not None or hi is not None):
        raise kit.bad('automatic', 'out_of_range', 'automatic takes no lo / hi')
    if (lo is None) != (hi is None):
        raise kit.bad('hi' if hi is None else 'lo', 'missing', 'a fixed range needs lo and hi')
    if lo is not None:
        lo = kit.number(lo, 'lo')
        hi = kit.number(hi, 'hi')
        if not lo < hi:
            raise kit.bad('hi', 'out_of_range', 'hi is greater than lo')
    return {'chart': chart, 'axis': axis, 'label': label, 'automatic': automatic, 'lo': lo, 'hi': hi}


def _legend(chart, visible=None, position=None, orientation=None):
    _chart_id(chart)
    if visible is None and position is None and orientation is None:
        raise kit.bad('visible', 'empty', 'give visible, position or orientation')
    return None


def _series(chart, name, color=None, width=None, style=None, marker=None, visible=None):
    _chart_id(chart)
    if not name.strip():
        raise kit.bad('name', 'empty', 'the series name is required')
    if color is not None:
        text = color.strip()
        if not (len(text) == 7 and text[0] == '#' and all(c in '0123456789abcdefABCDEF' for c in text[1:])):
            raise kit.bad('color', 'out_of_range', 'a colour is #rrggbb')
    if width is not None:
        kit.number(width, 'width', lo=0.0, lo_open=True)
    if all(v is None for v in (color, width, style, marker, visible)):
        raise kit.bad('visible', 'empty', 'give at least one property')
    return None


def _zoom(chart, notches):
    _chart_id(chart)
    if notches == 0 or abs(notches) > 50:
        raise kit.bad('notches', 'out_of_range', 'a non-zero number of wheel notches, at most 50 either way')
    return None


def _export(chart, path):
    _chart_id(chart)
    return {'chart': chart, 'path': str(kit.output_path(path, 'path', ['.csv']))}


def _flag(name, desc, **kw):
    return Param(name, 'boolean', description=desc, **kw)


def _chart_param():
    return Param('chart', 'integer', description='the chart id (widgets.chart.list)')


def _function_ops() -> list:
    return [
        Operation('widgets.function1.check', FAMILY, function_rules.check_function1, (
            Param('function1', 'object', schema=_FUNC,
                  description='{type, params {key: text}, table [[x, y], ...], children {entry: Function1}}'),
            Param('label', 'string', required=False, default='Value', description='the value\'s name in a refusal'),
            Param('standard_units', 'boolean', required=False, default=True,
                  description='false when the host reads the value in non-standard units (the swirl rpm)'),
            Param('types', 'array', required=False, nullable=True, default=None,
                  schema={'type': ['array', 'null'], 'items': {'type': 'string'}},
                  description='the types the host offers at the top (null: every hosted type)')),
            result='object', errors=('validation_failed',), needs_case=False, reads=False,
            description='The Function1 editor by value: the Function1 its host stores (empty params '
                        'dropped, as the editor does) and its OpenFOAM entry, or what OpenFOAM 13 refuses '
                        '(validation_failed, field function1, code out_of_range, the editor\'s message). '
                        'A type the editor does not offer there: not_a_choice. Each host\'s own command '
                        'takes the same object.',
            source='view.widgets.function1_editor.Function1Editor.validate'),
        Operation('widgets.function2.check', FAMILY, function_rules.check_function2, (
            Param('function2', 'object', schema=_FUNC,
                  description='{type, params, table (uniformTable rows), children {entry: Function1 or '
                              'Function2}}'),
            Param('label', 'string', required=False, default='Value', description='the value\'s name in a refusal')),
            result='object', errors=('validation_failed',), needs_case=False, reads=False,
            description='The Function2 editor by value (a function of two arguments): the Function2 its '
                        'host stores and its OpenFOAM entry, or what OpenFOAM 13 refuses.',
            source='view.widgets.function1_editor.Function2Editor.validate'),
    ]


def _chart_ops() -> list:
    c = CHART_PART
    nf = ('not_found',)
    return [
        live('widgets.chart.list', c, 'charts', result='array',
             description='The charts of the window (residuals, monitors, plots, chart cards): '
                         '[{chart, title, shown, series, has_data, log_y, properties_open}].'),
        live('widgets.chart.state', c, 'state', [_chart_param()], check=_chart, errors=nf,
             description='One chart: its saved style, the effective properties of each series, the '
                         'visible x and y ranges, log scale, legend, whether its properties panel is open.'),
        live('widgets.chart.axis.set', c, 'setAxis', [
            _chart_param(), Param('axis', 'string', choices=AXES),
            Param('label', 'string', required=False, nullable=True, description='the axis label ("" clears)'),
            _flag('automatic', 'Automatic range: drop the fixed range', required=False, default=False),
            Param('lo', 'number', required=False, nullable=True, description='fixed range, low (data units)'),
            Param('hi', 'number', required=False, nullable=True, description='fixed range, high')],
            check=_axis, errors=nf,
            description='Edit axis... / Automatic range of the chart\'s context menu: the axis label and '
                        'range.'),
        live('widgets.chart.log.set', c, 'setLogY', [_chart_param(), _flag('on', 'log scale of the y axis')],
             check=_chart, errors=nf, description='Log scale (context menu over the y axis).'),
        live('widgets.chart.legend.set', c, 'setLegend', [
            _chart_param(), _flag('visible', 'show the legend', required=False, nullable=True),
            Param('position', 'string', required=False, nullable=True, choices=LEGEND_POSITIONS),
            Param('orientation', 'string', required=False, nullable=True, choices=LEGEND_ORIENTATIONS)],
            check=_legend, errors=nf, description='Hide legend / Edit legend... (context menu over the legend).'),
        live('widgets.chart.series.set', c, 'setSeries', [
            _chart_param(), Param('name', 'string', description='the series (widgets.chart.state)'),
            Param('color', 'string', required=False, nullable=True, description='#rrggbb'),
            Param('width', 'number', required=False, nullable=True, description='line width, px'),
            Param('style', 'string', required=False, nullable=True, choices=LINE_STYLES),
            Param('marker', 'string', required=False, nullable=True, choices=MARKERS),
            _flag('visible', 'show the curve', required=False, nullable=True)],
            check=_series, errors=nf,
            description='Hide curve / Edit curve... (context menu over a curve). Unknown series: not_found.'),
        live('widgets.chart.properties.show', c, 'showProperties', [
            _chart_param(), _flag('visible', 'open (true) or close the properties panel'),
            Param('focus', 'string', required=False, nullable=True, choices=FOCUS,
                  description='open it on an axis, a curve or the legend (Edit ..., a double-click on it)'),
            Param('series', 'string', required=False, nullable=True, description='the curve, with focus curve')],
            check=_chart, errors=nf,
            description='Properties... of the context menu, or a double-click on an axis, a curve or the '
                        'legend: the chart\'s properties panel (then workspace.chart_properties.*).'),
        live('widgets.chart.zoom', c, 'zoom', [
            _chart_param(), Param('notches', 'integer', description='mouse wheel notches; positive zooms in')],
            check=_zoom, errors=nf, description='The mouse wheel over the chart: zoom the time window.'),
        live('widgets.chart.export', c, 'export', [
            _chart_param(), Param('path', 'string', kind='path_out', description='a .csv file in an allowed folder')],
            check=_export, errors=nf,
            description='Export Data: the chart\'s data to a CSV file, its first column the x axis. No data '
                        'yet: precondition_failed no_data.'),
    ]


def _notice_ops() -> list:
    n = NOTICE_PART
    return [
        live('widgets.error_notice.state', n, 'state',
             description='The error notice: open, the message, the error report, the log folder, the '
                         'number of errors since it opened. None shown yet: precondition_failed no_notice.'),
        live('widgets.error_notice.copy_report', n, 'copyReport',
             description='Copy report: the error report on the clipboard; the result holds it too.'),
        live('widgets.error_notice.open_log_folder', n, 'openLogFolder', [
            _flag('open', 'ask the desktop to open the folder (the button does)', required=False, default=True)],
            description='Open log folder: the folder of the log; open false only names it.'),
    ]


def operations() -> list:
    return _function_ops() + _chart_ops() + _notice_ops()


# FF-0259 (owner's decision 2026-11-19): a chart is named by its stable id, the one
# its properties panel shows (``chart-<n>``, foamflow/base/plot/chart_ids.py). The
# serial number widgets.chart.list used to answer (1, 2, ...) still names the
# chart it named in this window (a recorded call keeps working).
CHART_ID_PREFIX = 'chart-'


def _chart_id(chart):      # noqa: F811
    if isinstance(chart, str) and chart.startswith(CHART_ID_PREFIX) and len(chart) > len(CHART_ID_PREFIX):
        return
    if isinstance(chart, str) and chart.isdigit() and int(chart) >= 1:       # an old serial (value alias)
        return
    if isinstance(chart, bool) or not isinstance(chart, int) or chart < 1:
        raise kit.bad('chart', 'wrong_type', 'a chart id (chart-<n>, from widgets.chart.list or the chart '
                                             'properties; the serial number of this window also works)')


def _chart_param():      # noqa: F811
    return Param('chart', 'string', schema={'type': 'string', 'pattern': '^(chart-.+|[1-9][0-9]*)$'},
                 description='the chart id shown in its properties (chart-<n>, widgets.chart.list); '
                             'the serial number of this window (1, 2, ...; old callers) also works')


def _old_serial(value):
    """Value alias (FF-0294 mechanism) of the ``chart`` parameter: the serial
    number widgets.chart.list answered before FF-0259 (an integer) is passed on
    as its decimal text; the window resolves it to the chart it named."""
    if isinstance(value, int) and not isinstance(value, bool):
        return str(value)
    return value


CHART_OPS = ('widgets.chart.state', 'widgets.chart.axis.set', 'widgets.chart.log.set', 'widgets.chart.legend.set',
             'widgets.chart.series.set', 'widgets.chart.properties.show', 'widgets.chart.zoom',
             'widgets.chart.export')
VALUE_ALIASES = {op_id: {'chart': _old_serial} for op_id in CHART_OPS}

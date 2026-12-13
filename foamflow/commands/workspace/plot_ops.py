# -*- coding: utf-8 -*-
"""The Results > Plots editor, by value (S6-5 part a1).

The editor (``foamflow/view/results/plots/plots_page.py`` ``PlotEditor``, its
builder ``plot_editor_builder.py``) keeps one plot definition per card and
saves the definition being edited 400 ms after any edit (its autosave). Its
store writes are the definition's add / update / remove
(``PlotDefinitionManager``), the plot's function object (project record and
the case's controlDict: Add as function object; moved on a rename, removed on
a delete or when the plot stops being a sample) and Save as surface (a line
scaffold).

* ``workspace.plot_editor.state`` -- the plot being edited, its name and kind,
  the cards, the status line; with ``controls`` the editor's controls
  (object name, type, value, shown, enabled) for the kind shown.
* ``.select`` / ``.new`` / ``.save`` / ``.duplicate`` / ``.delete`` -- a card
  click, "＋ New plot", the autosave, a card's duplicate and delete (the window
  deletes without a question: the click is the yes, ``confirm`` by value).
* ``.function_object.add``, ``.line.save_surface`` -- the two buttons that
  write the store besides the definition.
* ``.control.set`` -- the rule-driven route of every value control of the
  editor, named by its object name (the ids of control_coverage.json,
  ``w:results:PlotEditor[<kind>]:<name>``): a text box takes a string (typed,
  then left), a choice its item's data or text (an editable choice takes any
  text), a box or a checkable button a boolean (clicked when it differs), a
  number box a number within its limits, a table rows of cell texts. The
  edit runs the editor's own signals, so the autosave stores it; the pending
  save then runs at once (result ``saved`` / ``status``).
* ``.control.trigger`` -- a button by object name (clicked as the user
  clicks it). A button that asks for a file in a dialog is refused with the
  operation that takes the path: ``.export_csv``, ``.export_profile``,
  ``.curve.import``, ``.experiment.set``; the data table's modal dialog is
  ``.data`` (its text, a text source).

``kind`` (optional, every control op): the editor first switches to that kind
of plot, as a click on its type chip does. A control that is not shown for
the kind shown: ``precondition_failed`` reason ``not_shown``; disabled:
``disabled``; a button given to ``control.set``: ``not_applicable`` reason
``button``.

Each runs one method of the editor's provider (``host.attach('plot_editor',
...)``: the editor the Plots page built on the project's definitions); none:
``precondition_failed`` reason ``no_window`` / ``no_plot_editor``.
"""
from __future__ import annotations

from ..operations import Operation, Param
from ..shell import kit
from ..shell import host

FAMILY = 'workspace'
PART = 'plot_editor'
_SRC = 'view.results.plots.plots_page.PlotEditor'
_MIXIN = 'view.results.plots.plot_editor_builder.PlotBuilderMixin'

#: the editor's kinds of plot (the type chips), as ``PlotEditor.kind()`` names them
KINDS = ('line', 'curve', 'wall', 'time', 'fft', 'hist', 'scatter')

#: buttons that ask for a file in a dialog -> the operation that takes the path
PATH_BUTTONS = {
    'results.plots.exportCsv': 'workspace.plot_editor.export_csv',
    'results.plots.profile': 'workspace.plot_editor.export_profile',
    'results.plots.curve.import': 'workspace.plot_editor.curve.import',
    'results.plots.dataTable': 'workspace.plot_editor.data',
}
#: a box that asks for a file when it is ticked without one
PATH_BOXES = {'results.plots.compare.experiment': 'workspace.plot_editor.experiment.set'}


def _kind():
    return Param('kind', 'string', required=False, default=None, nullable=True, choices=KINDS,
                 description='switch the editor to this kind of plot first (its type chip); null: the kind shown')


def _plot():
    return Param('plot', 'string', description='the plot definition (its uuid; see workspace.plot_editor.state)')


def _control():
    return Param('control', 'string', description='the object name of the control (as in control_coverage.json '
                                                  'w:results:PlotEditor[<kind>]:<name>)')


def _check_control(control=None, **rest):
    if not isinstance(control, str) or not control.strip():
        raise kit.bad('control', 'empty', 'an object name of the editor (see workspace.plot_editor.state controls)')
    return None


def _check_path(field, suffixes=()):
    def check(**kwargs):
        kit.output_path(kwargs.get(field), field, suffixes)
        return None
    return check


def _check_in_path(path=None, **rest):
    from pathlib import Path
    if not isinstance(path, str) or not path.strip():
        raise kit.bad('path', 'empty', 'a file path is required')
    if not Path(path).is_absolute():
        raise kit.bad('path', 'wrong_type', 'the path must be absolute')
    if not Path(path).is_file():
        raise kit.bad('path', 'schema_refused', f'no file {path}', reason='not_found')
    return None


def _w(op_id, method, params=(), description='', source='', **kw):
    errors = tuple(kw.pop('errors', ())) + ('not_found',)
    return kit.live(op_id, PART, method, params, description=description, errors=errors,
                    source=source or f'{_SRC}.{method}', **kw)


async def _save_surface():
    target = host.part(PART)
    return await target.saveLineSurface()


def operations() -> list:
    return _operations_a1() + _operations_a2() + _operations_dplot()


def _operations_a1() -> list:
    write = dict(writes=True, transaction='layer', needs_case=True)
    return [
        _w('workspace.plot_editor.state', 'state',
           (Param('controls', 'boolean', required=False, default=False,
                  description='also list the controls of the kind shown (name, type, value, shown, enabled)'),),
           description='query: the Plots editor: plot being edited {plot, name, kind}, the cards [{plot, name, '
                       'kind}], the status line, the kinds; with controls the editor\'s controls'),
        _w('workspace.plot_editor.select', 'select', (_plot(),),
           description='A click on a plot card: the editor loads that definition. Result: the editor state'),
        _w('workspace.plot_editor.new', 'new', (_kind(),), **write,
           description='"＋ New plot": a clean definition of the kind shown (or kind) with the default '
                       'settings, whatever plot is current, named as the window names it (owner question 18; '
                       'workspace.plot_editor.duplicate_current copies the current plot). Result {plot, name, kind}'),
        _w('workspace.plot_editor.save', 'save', (), errors=('conflict', 'validation_failed'), **write,
           description='The editor\'s autosave: store the definition being edited (its function object follows a '
                       'rename and the plot\'s kind). No plot being edited: precondition_failed no_plot; another '
                       'plot of that name: conflict name_taken; options refused: validation_failed. The window '
                       'shows the same refusal in its status line'),
        _w('workspace.plot_editor.duplicate', 'duplicate', (_plot(),), **write,
           description='A card\'s duplicate: a copy named "<name> copy" (then "copy 2", ...), loaded in the '
                       'editor. Result {plot, name, kind}'),
        _w('workspace.plot_editor.delete', 'delete', (_plot(),), destructive=True,
           plan_op='workspace.plot_editor.state', **write,
           description='A card\'s delete (the window asks nothing: the click is the yes): the definition and its '
                       'function object. Result {removed, function_object}'),
        _w('workspace.plot_editor.function_object.add', 'addFunctionObject', (),
           errors=('execution_failed',), source=f'{_MIXIN}._addFunctionObjectClicked', **write,
           description='Add as function object: the line / curve / wall sample as an OpenFOAM sets function '
                       'object (project and the case\'s controlDict). A plot that cannot be one: execution_failed '
                       'reason refused with the window\'s text. Result {status}'),
        Operation('workspace.plot_editor.line.save_surface', FAMILY, _save_surface, (),
                  result='object', errors=('precondition_failed', 'execution_failed'),
                  description='Save as surface (along a line): the line P1-P2 with its points as a new line '
                              'surface. Result {surface, status}', reads=True, writes=True, needs_case=True,
                  long_running=True, transaction='layer', paths_declared=True,
                  source=f'{_MIXIN}._saveLineSurface'),
        _w('workspace.plot_editor.control.set', 'controlSet',
           (_control(), Param('value', 'any', description='string (text box, choice), boolean (box, checkable '
                                                          'button), number (number box), array of rows of '
                                                          'strings (table)'), _kind()),
           errors=('not_applicable',), check=_check_control, **write,
           description='Set one value control of the editor as the user does (rule by control type); the '
                       'autosave stores it at once. Result {control, value, saved, status}'),
        _w('workspace.plot_editor.control.trigger', 'controlTrigger', (_control(), _kind()),
           errors=('not_applicable', 'validation_failed'), check=_check_control, **write,
           description='Click one button of the editor (Plot, Swap, ＋ Series, ＋ Point, the type chips, ...). '
                       'A button that asks for a file: validation_failed (field code not_applicable) with '
                       'the operation that takes the path. Result {control, status}'),
        _w('workspace.plot_editor.export_csv', 'exportCsv',
           (Param('path', 'string', kind='path_out', description='the .csv file to write'),),
           check=_check_path('path', ('.csv',)),
           description='Export CSV with the file named: the plotted data. Not plotted: precondition_failed '
                       'no_data. Result {path, status}', source=f'{_MIXIN}._exportCsv'),
        _w('workspace.plot_editor.export_profile', 'exportProfile',
           (Param('path', 'string', kind='path_out', description='the OpenFOAM table file to write'),),
           check=_check_path('path'),
           description='OpenFOAM profile with the file named: the plotted x, y as an OpenFOAM table. Not '
                       'plotted: precondition_failed no_data. Result {path, status}',
           source=f'{_MIXIN}._exportProfile'),
        _w('workspace.plot_editor.curve.import', 'importCurve',
           (Param('path', 'string', kind='path', description='a CSV / .dat / .txt of points, or an STL edge'),),
           errors=('execution_failed',), check=_check_in_path, **write,
           description='Import CSV / STL edge... with the file named: the curve\'s points. Result {points}',
           source=f'{_MIXIN}._importCurve'),
        _w('workspace.plot_editor.experiment.set', 'experimentSet',
           (Param('on', 'boolean', description='compare with experiment data'),
            Param('path', 'string', kind='path', required=False, default=None, nullable=True,
                  description='the data file (x, y columns); needed to turn it on when none is chosen')),
           **write,
           description='Compare with > Experiment: on with the data file named (the window asks for it), or '
                       'off. Result {on, file}', source=f'{_MIXIN}._experimentToggled'),
        _w('workspace.plot_editor.data', 'data', kit.text_params(), result='text_lines', text_source=True,
           check=kit.check_page,
           description='The plotted data as the data table shows it (its Copy all text), one page of lines. '
                       'Not plotted: precondition_failed no_data', source=f'{_SRC}.showDataTable'),
    ]


# ----------------------------------------------------------------------------- part a2
#: buttons whose work goes on after the click (a sample, a trace, a scan of the
#: case): ``.control.run`` awaits it; ``.control.trigger`` refuses them
ASYNC_BUTTONS = ('results.plots.plot', 'results.plots.curve.pathline.trace', 'results.plots.wall.scan')
#: "Over time > Frequency (FFT)" Browse... asks for the series file: its box ``file`` takes the path
PATH_BUTTONS['fftBrowse'] = 'workspace.plot_editor.control.set'

#: the properties panel of a chart (chart_properties.py ChartPropertiesPanel): one per chart that opened it
CHART_PART = 'chart_properties'
_CHART_SRC = 'view.results.plots.chart_properties.ChartPropertiesPanel'


async def _control_run(control=None, kind=None):
    _check_control(control=control)
    return await host.part(PART).controlRun(control, kind)


def _panel():
    return Param('panel', 'integer', description='the panel (its index in workspace.chart_properties.list)')


def _check_panel(panel=None, **rest):
    if isinstance(panel, bool) or not isinstance(panel, int) or panel < 0:
        raise kit.bad('panel', 'wrong_type', 'a panel index (0 or more)')
    if 'control' in rest:
        _check_control(control=rest['control'])
    return None


def _operations_a2() -> list:
    write = dict(writes=True, transaction='layer', needs_case=True)
    return [
        Operation('workspace.plot_editor.control.run', FAMILY, _control_run, (_control(), _kind()),
                  result='object', errors=('not_found', 'not_applicable', 'precondition_failed',
                                           'validation_failed'),
                  description='Click one of the editor\'s buttons whose work goes on after the click and wait '
                              'for it: ▸ Plot (sample and draw), Trace (the pathline into the curve\'s points), '
                              'Rescan patches. Result {control, status, plotted}: plotted is true when the '
                              'editor holds plotted data afterwards', reads=True, writes=True, needs_case=True,
                  long_running=True, transaction='layer', source=f'{_SRC}.plot'),
        kit.live('workspace.chart_properties.list', CHART_PART, 'panels', result='array',
                 description='query: the chart properties panels open now [{panel, title, series, shown}] (a '
                             'plot tab carries one; another chart\'s "Properties..." opens one)',
                 source=f'{_CHART_SRC}'),
        kit.live('workspace.chart_properties.state', CHART_PART, 'state', (_panel(),), check=_check_panel,
                 errors=('not_found',),
                 description='query: one panel\'s controls [{control, type, value, enabled}] as it reads them '
                             'from its chart. No such panel: not_found reason no_panel',
                 source=f'{_CHART_SRC}.refresh'),
        kit.live('workspace.chart_properties.set', CHART_PART, 'setControl',
                 (_panel(), _control(), Param('value', 'any', description='boolean (box), string (choice: '
                                                                       'item data or text; text box), number')),
                 check=_check_panel, errors=('not_found', 'not_applicable'),
                 description='Set one control of a chart\'s properties panel as the user does (Curve, Show, Line '
                             'width / style, Marker, Title, axis Label, Automatic range, Min, Max, Log scale, '
                             'legend Show / Position / Orientation); the chart redraws. A panel not shown: '
                             'precondition_failed not_shown; a disabled control: disabled. Result {control, value}',
                 source=f'{_CHART_SRC}'),
    ]


# ----------------------------------------------------------------------------- D-PLOT (2026-11-18)
#: FF-0448 / FF-0449: Export CSV now offers CSV or tab-separated text (export_data), and
#: "Export image..." writes the plot image to a file the user names (export_image)
PATH_BUTTONS['results.plots.exportCsv'] = 'workspace.plot_editor.export_data'
PATH_BUTTONS['results.plots.exportImage'] = 'workspace.plot_editor.export_image'
DATA_FORMATS = ('csv', 'txt', 'profile')


def _check_data(path=None, fmt='csv', **rest):
    if fmt not in DATA_FORMATS:
        raise kit.bad('fmt', 'not_a_choice', f'one of {list(DATA_FORMATS)}')
    suffixes = {'csv': ('.csv',), 'txt': ('.txt',), 'profile': ()}[fmt]
    kit.output_path(path, 'path', suffixes)
    return None


def _operations_dplot() -> list:
    return [
        _w('workspace.plot_editor.export_data', 'exportData',
           (Param('path', 'string', kind='path_out', description='the file to write (.csv for csv, .txt for txt)'),
            Param('fmt', 'string', required=False, default='csv', choices=DATA_FORMATS,
                  description='csv; txt (tab-separated); profile (OpenFOAM table of the first column)')),
           errors=('execution_failed',), check=_check_data,
           description='Export CSV (CSV or tab-separated text) / OpenFOAM profile with the file named: the '
                       'plotted data. Not plotted: precondition_failed no_data; not written: execution_failed '
                       'write_failed (the status line says why). Result {path, status}',
           source=f'{_MIXIN}._exportCsv'),
        _w('workspace.plot_editor.export_image', 'exportImage',
           (Param('path', 'string', kind='path_out',
                  description='the image file to write; its suffix is the format of the export block '
                              '(.png, .svg or .pdf)'),),
           errors=('execution_failed',), check=_check_path('path', ('.png', '.svg', '.pdf')),
           description='Export image... with the file named: the plot image in the format, size and style of '
                       '"8 · Image export". Not plotted: precondition_failed no_data; a suffix that is not the '
                       'format of the block: validation_failed; not written: execution_failed write_failed. Result '
                       '{path, format, status}', source=f'{_SRC}.exportImage'),
    ]

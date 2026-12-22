# -*- coding: utf-8 -*-
"""Show steps (planning/MCP_SHOW_STEPS_PLAN_2026-12-20.md, §3.2 items 5-7, package WF4): actions,
Results graphics and the viewport.

* :func:`kind_of` sorts an operation into ``'field'`` (it writes values that live in form controls; the
  controller shows each field), ``'action'`` (a button or menu command: import, load, initialise, start / stop,
  save, export, undo, add / remove ..., or any long-running job), ``'graphics'`` (the Results workspace graphics
  and the viewport: contours, vectors, streamlines, iso-surfaces, colour bars, camera, mesh display, scenes) or
  ``'read'`` (no change: queries, catalogue, results data, status; never shown or held).
* :func:`show_action` flashes the button that does the operation (visual only: ``setDown`` for a moment, never
  ``click()`` or ``trigger()``), awaits the real execute, then holds the result for the set seconds. A long-running
  operation returns its job at once; the job shows its own progress and is not waited for.
* :func:`show_graphics` brings the Results workspace / viewport into view, awaits the execute, lets the viewport
  draw, then holds.

Nothing here writes the store, adds an undo step, emits a signal that writes, or blocks the GUI thread (every
wait is ``asyncio.sleep`` on the GUI loop). The classification is reviewed in ``_logs/show_steps_kinds.md``
(``tools/show_steps_kinds_report.py``).
"""
from __future__ import annotations

import asyncio
import inspect
import logging
import re
from typing import Iterable, Optional

logger = logging.getLogger(__name__)

KINDS = ('field', 'action', 'graphics', 'read')

# ------------------------------------------------------------------------------------------------ kind_of
# The Results workspace graphics and the viewport (§3.2 item 6). A write or a view command here is 'graphics';
# a query here is still 'read'.
GRAPHICS_PREFIXES = (
    'viewport.',
    'results.graphic_view.', 'results.graphic_edit.', 'results.graphics.', 'results.scenes.', 'results.sections.',
    'workspace.graphic.', 'workspace.graphic_editor.', 'workspace.mesh_display.', 'workspace.view_setting.',
    'workspace.scene.', 'workspace.display_state.', 'workspace.tree.eye.', 'workspace.surface.',
    'results.surfaces.',
)

# Last id segment (or its first word) of a command that a button or menu runs (§3.2 item 5).
ACTION_VERBS = frozenset({
    'add', 'apply_recipe', 'attach', 'batch', 'cancel', 'carry', 'clean', 'clear', 'close', 'compute', 'continue',
    'convert', 'copy', 'copy_back', 'create', 'deactivate', 'decode', 'delete', 'discard', 'duplicate',
    'ensure', 'export', 'force_stop', 'generate', 'generate_and_run', 'import', 'initialize', 'kill', 'load',
    'materialize', 'move', 'new', 'open', 'prune', 'quit', 'record', 'register', 'release', 'reload', 'remove',
    'rename', 'report', 'reset', 'restore', 'run', 'save_as', 'save_copy', 'save_new', 'screenshot', 'stage',
    'start', 'stop', 'trigger', 'undo', 'update', 'write', 'existing_case', 'recreate', 'to_initial',
    'latest_time_to_zero', 'energy_on', 'quick_mid_plane', 'quick_graphic', 'press', 'toggle', 'play',
    'render', 'arrange', 'minimise', 'pop_out', 'activate', 'jump', 'step', 'button', 'focus', 'reveal',
    'refresh', 'select', 'click', 'draw', 'zoom', 'fit', 'roll', 'look_along', 'snap_axis', 'standard_view',
    'action', 'show', 'montage', 'sweep', 'camera_path', 'place', 'snapshot',
})
# First words of a command's last segment ('export_cells_job', 'remove_function', 'clear_partial' ...).
ACTION_WORDS = frozenset({
    'add', 'cancel', 'clear', 'compute', 'copy', 'create', 'delete', 'discard', 'drop', 'duplicate', 'export',
    'import', 'load', 'record', 'remove', 'rename', 'report', 'show',
})
# ... and last words ('fo_report_delete', 'injection_tables.prune').
_ACTION_SUFFIXES = ('_delete', '_remove', '_create', '_clear', '_import', '_export', '_run', '_start', '_stop')
# Last segments of a view command that changes what is shown without writing (camera, toolbars, docks, panels).
VIEW_VERBS = frozenset({
    'set', 'toggle', 'trigger', 'fit', 'roll', 'look_along', 'snap_axis', 'standard_view', 'restore', 'action',
    'select', 'zoom', 'zoom_box', 'time_step', 'step', 'jump', 'press', 'click', 'draw', 'render', 'play',
    'cancel', 'clear', 'open', 'close', 'arrange', 'minimise', 'pop_out', 'activate', 'focus', 'reveal',
    'refresh', 'edit', 'button', 'new', 'apply', 'by', 'group', 'shortcut_press', 'tool_cancel',
    'selection_clear', 'selection_extract', 'cells_select', 'items_select', 'page_select',
    'time_toolbar_show', 'editor_button', 'add_to_window', 'show_in_graphic', 'show_in_scene', 'video_record',
    'streamlines_export', 'streamline_output_load', 'field_values_copy', 'tab_select', 'macro_play', 'shot',
    'copy', 'export', 'export_csv', 'export_data', 'export_image', 'export_profile', 'edit_camera_path',
    'quit', 'show', 'filter',
})
# Long-running computations that only read (results data): never held.
READ_JOBS = frozenset({
    'evaluate', 'evaluate_job', 'sample', 'read_series', 'build_data', 'value_range', 'probe', 'particle_frames',
    'snap_point', 'compile_check', 'evaluate_patch', 'info', 'wait', 'decode', 'validate', 'eligibility',
})

# Explicit decisions the rules above do not reach (reviewed in _logs/show_steps_kinds.md).
OVERRIDES = {
    # dialog forms: the values sit in form controls, the button only confirms them
    'monitors.point.create': 'field', 'monitors.surface.create': 'field', 'monitors.volume.create': 'field',
    'monitors.force.create': 'field', 'monitors.function_object.create': 'field',
    'results.cell_selections.create': 'field', 'initialization.section.create': 'field',
    'initialization.section.edit': 'field', 'models.multiphase.add_pair': 'field',
    'expressions.expression.add': 'field', 'expressions.expression.edit': 'field',
    'dynamic_mesh.rigid_body.body.add': 'field', 'dynamic_mesh.motion_definition.add': 'field',
    'dynamic_mesh.motion_definition.update': 'field', 'dynamic_mesh.rigid_body.body.update': 'field',
    'dynamic_mesh.moving_boundary.update': 'field', 'materials.create_blank': 'field',
    'results.surfaces.function_object_set': 'field',
    # page saves and settings that write the shown page's values
    'boundary.window.save': 'field', 'numerics.page.save_shown': 'field', 'initialization.page.save': 'field',
    'remesh.presets.apply': 'field', 'boundary.presets.apply': 'field', 'case_wizard.choices.apply': 'field',
    # commands whose id reads like a setter
    'app_settings.solver_environment.validate': 'action', 'app_settings.v13_readiness.run': 'action',
    'mesh.quality.check': 'action', 'initialization.diagnostics.run': 'action', 'workflow.validate': 'action',
    'workflow.evidence_report': 'action', 'window.project.save': 'action', 'window.project.save_as': 'action',
    'window.project.save_copy': 'action', 'project.save_as': 'action', 'mesh.import.run': 'action',
    'results.scenes.export3d': 'action', 'results.media.screenshot': 'action',
    'results.media.record_video': 'action', 'results.reports.export': 'action', 'results.plots.export_data': 'action',
    'results.plots.export_image': 'action', 'results.reports.case_report_figures': 'action',
    'results.surfaces.editor.export': 'action', 'results.cell_selections.export_cells': 'action',
    'results.cell_selections.export_cells_job': 'action', 'results.cell_selections.report': 'action',
    'results.cell_selections.report_job': 'action', 'results.reports.compute': 'action',
    'remesh.zones.preview': 'action', 'expressions.expression.materialize': 'action',
    'results.expressions.materialize': 'action', 'parallel.environment.set': 'action',
    'workspace.quantities.open_dialog': 'action', 'workspace.images.recipe.show': 'action',
    'workspace.plot_editor.control.set': 'field', 'window.theme.set': 'action',
    'workspace.images.preset.save': 'action', 'workspace.images.settings.save': 'action', 'workspace.plot.function_object.remove': 'action',
    'window.terminal.open': 'action', 'window.page.open': 'action', 'shell.page.select': 'action',
    'window.project.open': 'action', 'window.project.close': 'action', 'window.project.new': 'action',
    'app.quit': 'action', 'jobs.cancel': 'action', 'monitoring.watch.start': 'action',
    'monitoring.watch.stop': 'action', 'mesh.import.cancel': 'action', 'case_tools.folder.open': 'action',
    'workflow.open_base_config_folder': 'action',
    # graphics that write a display list or a camera, by an id the prefixes miss
    'results.graphics.render': 'graphics', 'workspace.animations.play': 'graphics',
    'workspace.animations.render': 'action', 'workspace.quantities.show_in_scene': 'graphics',
    'workspace.cell_selection.show_in_graphic': 'graphics', 'workspace.application_docks.toggle': 'action',
    'workspace.graphic_editor.undo': 'action', 'workspace.graphic_editor.reset': 'action',
    # reads the rules would hold
    'viewport.pick': 'read', 'viewport.snapshot': 'read', 'results.graphics.probe': 'read',
    'results.graphic_view.field_values': 'read', 'results.graphic_view.histogram': 'read',
    'results.graphic_view.selection_read': 'read', 'results.graphic_view.field_values_copy': 'read',
    'results.graphics.inspect_effect': 'read', 'results.graphic_edit.colormap_check': 'read',
    'results.graphic_edit.colormap_export': 'read', 'results.graphic_edit.fields_announce': 'read',
    'results.graphic_edit.wall_shear_stress_announce': 'read', 'workspace.graphic.properties': 'read',
    'results.scenes.shot': 'read', 'monitoring.solve.wait': 'read', 'remesh.mesh_scale.info': 'read',
    'remesh.eligibility.evaluate': 'read', 'results.context.refresh': 'read', 'results.context.bind': 'read',
    'results.context.rebind': 'read', 'results.media.decode': 'read', 'workflow.detect_manual_edits': 'read',
    'console.load_full_log': 'read', 'widgets.function1.check': 'read', 'widgets.function2.check': 'read',
    'case_wizard.choices.plan': 'read', 'models.fvmodels.additional.template': 'read',
    'results.scaffolds.construct_plane_from': 'read', 'results.reports.rows_export': 'read',
    'results.reports.case_report_template_save': 'action', 'workspace.plot_editor.data': 'read',
    'docks.charts.data': 'read', 'docks.residuals.data': 'read', 'results.graphic_view.pages': 'read',
    'results.graphic_view.shortcuts': 'read', 'results.graphic_view.find_by_id': 'read',
    'workspace.animations.recipes': 'read', 'materials.library.plot': 'read', 'materials.library.entry': 'read',
    'results.graphics.particle_frames': 'read', 'results.graphics.value_range': 'read',
}

_QUERY_WORDS = frozenset({'get', 'list', 'state', 'status', 'describe', 'kinds', 'validate', 'check', 'plan',
                          'info', 'schema', 'catalog', 'catalogue', 'hash', 'options', 'offered', 'references',
                          'formats', 'data', 'preview', 'snapshot', 'summary', 'last', 'current', 'symbols',
                          'grammar', 'usage', 'parse', 'format', 'match', 'search', 'find', 'lines', 'text', 'log'})


def _op_id(op) -> str:
    return op if isinstance(op, str) else getattr(op, 'id', '')


def _resolve(op):
    """The registry operation for ``op`` (an Operation or an id)."""
    if not isinstance(op, str):
        return op
    from foamflow.commands.registry import default_registry
    reg = default_registry()
    try:
        return reg.operation(op)
    except Exception:          # an alias or an unknown id
        return reg.operations.get(op)


def _first_word(seg: str) -> str:
    return seg.split('_', 1)[0]


def kind_of(op) -> str:
    """``'field'``, ``'action'``, ``'graphics'`` or ``'read'`` for a registry operation (or its id).

    Order: the override table; a text source is a read; the graphics families (a write or a view command is
    graphics, a query is a read); a long-running job is an action unless it only computes results data; a write is
    an action when its last id segment names a command (add, remove, delete, export, import, load, run, save_as,
    start, stop, undo, ...), else a field; any other operation is an action when it names a window command
    (open, close, toggle, ...), else a read."""
    oid = _op_id(op)
    if oid in OVERRIDES:
        return OVERRIDES[oid]
    obj = _resolve(op)
    if obj is None:
        return 'read'
    if getattr(obj, 'is_text_source', False) or getattr(obj, 'text_source', False):
        return 'read'
    writes = bool(getattr(obj, 'writes', False))
    long_running = bool(getattr(obj, 'long_running', False))
    reads_only = bool(getattr(obj, 'reads', True)) and not writes
    last = oid.rsplit('.', 1)[-1]
    word = _first_word(last)
    query = last in _QUERY_WORDS or word in _QUERY_WORDS or last.endswith(('_state', '_get', '_list', '_options'))
    if oid.startswith(GRAPHICS_PREFIXES):
        if writes or long_running:
            return 'graphics'
        if query:
            return 'read'
        if last in VIEW_VERBS or last.endswith('_set') or word in VIEW_VERBS:
            return 'graphics'
        return 'read'
    if long_running:
        if writes:
            return 'action'
        if last in READ_JOBS or word in READ_JOBS or query:
            return 'read'
        return 'action'
    if writes:
        if last in ACTION_VERBS or word in ACTION_WORDS or last.endswith(_ACTION_SUFFIXES):
            return 'action'
        return 'field'
    if not reads_only:                       # reads=False, writes=False: a command (window.project.open ...)
        return 'read' if query else 'action'
    if query:
        return 'read'
    if last in VIEW_VERBS or last.endswith('_set') or last.endswith('.set'):
        return 'action'
    return 'read'


def classify(ops: Iterable) -> dict:
    """``{op id: kind}`` for ``ops`` (the report tool and the tests)."""
    return {_op_id(o): kind_of(o) for o in ops}


# ------------------------------------------------------------------------------------------------ buttons
_VALUE_CLASSES = frozenset({
    'QLineEdit', 'QComboBox', 'QCheckBox', 'QSpinBox', 'QDoubleSpinBox', 'QRadioButton', 'QTableWidget',
    'SciSpinBox', 'CheckedSpin', 'VectorWidget', 'QPlainTextEdit', 'QTextEdit', 'QListWidget', 'Swatch',
    'QSlider', 'QTreeWidget', 'QTableView', 'QListView', 'QLabel', 'QGroupBox', 'QWidget', 'QFrame'})
_IDENT = re.compile(r'^[A-Za-z_][A-Za-z0-9_]*$')
_coverage_cache: Optional[dict] = None


def _coverage() -> dict:
    """``{op id: [control ids]}`` from every family's coverage maps (``foamflow/commands/*/coverage*.py``,
    gathered by ``route_coverage.family_coverage``; the extra ``coverage_*.py`` maps add to ``COVERS``)."""
    global _coverage_cache
    if _coverage_cache is None:
        out: dict = {}
        try:
            from foamflow.commands.route_coverage import family_coverage
            for _family, covers, _not in family_coverage():
                for rid, ids in (covers or {}).items():
                    out.setdefault(rid, []).extend(i for i in ids if isinstance(i, str))
        except Exception:
            logger.debug('show steps: coverage maps not readable', exc_info=True)
        _coverage_cache = out
    return _coverage_cache


def button_specs(op_id: str, coverage: Optional[dict] = None) -> list:
    """What to look for in the window for ``op_id``'s button, in order:
    ``('name', objectName)``, ``('attr', owner class, attribute)``, ``('text', label)``. Value controls
    (``s:`` rows of an input widget) are left out; ``ctx.`` context-menu rows (built on demand) come last."""
    ids = (coverage if coverage is not None else _coverage()).get(op_id, [])
    first, last = [], []
    for cid in ids:
        if cid.startswith('w:'):
            first.append(('name', cid.rsplit(':', 1)[-1]))
        elif cid.startswith('r:'):
            path, _sep, leaf = cid[2:].partition('//')
            leaf = leaf.rsplit('#', 1)[0]
            if '::' in leaf:                                  # buttonMenu: plotButton@0::New XY Definition...
                button, _s, text = leaf.partition('::')
                first.append(('name', button.split('@', 1)[0]))
                last.append(('text', text))
            elif path.startswith('ctx.'):
                last.append(('text', leaf))
            elif _IDENT.match(leaf):
                first.append(('name', leaf))
            else:
                last.append(('text', leaf))
        elif cid.startswith('s:'):
            parts = cid.split(':')
            for i, p in enumerate(parts):
                if p in ('widget', 'action') and 0 < i < len(parts) - 1:
                    if p == 'widget' and len(parts) > i + 2 and parts[i + 1] in _VALUE_CLASSES:
                        break
                    first.append(('attr', parts[i - 1], parts[-1]))
                    break
    seen, out = set(), []
    for spec in first + last:
        if spec not in seen:
            seen.add(spec)
            out.append(spec)
    return out


def _norm(text: str) -> str:
    return (text or '').replace('&', '').rstrip('.').rstrip('…').strip().casefold()


def _is_press_button(w) -> bool:
    from PySide6.QtWidgets import QAbstractButton, QCheckBox, QRadioButton
    return isinstance(w, QAbstractButton) and not isinstance(w, (QCheckBox, QRadioButton))


def _alive(obj) -> bool:
    try:
        from shiboken6 import isValid
        return obj is not None and isValid(obj)
    except Exception:
        return obj is not None


def _visible(obj) -> bool:
    try:
        return bool(obj.isVisible())
    except Exception:
        return False


def _button_of_action(action):
    """A visible press button that shows ``action`` (a tool button in a toolbar), or None."""
    try:
        objs = action.associatedObjects() if hasattr(action, 'associatedObjects') else action.associatedWidgets()
    except Exception:
        return None
    for o in objs or ():
        if _is_press_button(o) and _visible(o):
            return o
    return None


def find_button(window, op_id: str, coverage: Optional[dict] = None):
    """The press button (or QAction) in ``window`` that runs ``op_id``; a visible, enabled one first. None when
    the coverage maps name none or none exists now (a page not yet created, a context menu)."""
    if window is None:
        return None
    specs = button_specs(op_id, coverage)
    if not specs:
        return None
    from PySide6.QtGui import QAction
    from PySide6.QtWidgets import QAbstractButton, QWidget
    try:
        buttons = [b for b in window.findChildren(QAbstractButton) if _is_press_button(b)]
        actions = list(window.findChildren(QAction))
    except Exception:
        return None
    found = []
    for spec in specs:
        if spec[0] == 'name':
            found += [b for b in buttons if b.objectName() == spec[1]]
            found += [a for a in actions if a.objectName() == spec[1]]
        elif spec[0] == 'attr':
            _kind, owner, attr = spec
            for w in [window, *window.findChildren(QWidget)]:
                if type(w).__name__ == owner:
                    # a Designer form keeps its actions on ``_ui`` (MainWindow._ui.actionSave; live check
                    # 2026-12-20: found nothing on the window itself)
                    for holder in (w, getattr(w, '_ui', None), getattr(w, 'ui', None)):
                        target = getattr(holder, attr, None) if holder is not None else None
                        if _is_press_button(target) or isinstance(target, QAction):
                            found.append(target)
                            break
        else:
            want = _norm(spec[1])
            if want:
                found += [b for b in buttons if _norm(b.text()) == want]
                found += [a for a in actions if _norm(a.text()) == want]
    found = [f for f in found if _alive(f)]
    if not found:
        return None

    def score(o):
        if isinstance(o, QAction):
            b = _button_of_action(o)
            return (0 if b is not None else 2, 0 if o.isEnabled() else 1)
        return (0 if _visible(o) else 2, 0 if o.isEnabled() else 1)
    return sorted(found, key=score)[0]          # sorted() is stable: coverage order breaks ties


def _flash_widget(target):
    """The widget to show pressed for ``target`` (a button, or the tool button of a QAction), or None."""
    from PySide6.QtGui import QAction
    if isinstance(target, QAction):
        return _button_of_action(target)
    return target if _is_press_button(target) and _visible(target) else None


def _scroll_into_view(widget) -> None:
    from PySide6.QtWidgets import QScrollArea
    try:
        p = widget.parentWidget()
        while p is not None:
            if isinstance(p, QScrollArea):
                p.ensureWidgetVisible(widget)
            p = p.parentWidget()
    except Exception:
        logger.debug('show steps: scroll failed', exc_info=True)


def flash_seconds(seconds: float) -> float:
    """How long a button looks pressed: a quarter of the hold, 0.08-0.25 s."""
    return min(0.25, max(0.08, 0.25 * float(seconds)))


async def flash(widget, seconds: float) -> bool:
    """Show ``widget`` pressed for :func:`flash_seconds`, then restore its own state. Visual only: ``setDown``
    emits no ``clicked`` / ``pressed`` signal, so nothing runs."""
    if widget is None or not _alive(widget):
        return False
    was = widget.isDown()
    try:
        widget.setDown(True)
        widget.update()
        await asyncio.sleep(flash_seconds(seconds))
    finally:
        if _alive(widget):
            widget.setDown(was)
            widget.update()
    return True


# ------------------------------------------------------------------------------------------------ pages
def _owner_page(window, widget):
    """The navigator page value whose page widget contains ``widget``, or None."""
    pages = getattr(window, '_menuPages', None) or {}
    for value, page in pages.items():
        try:
            pw = page.widget if page.isCreated() else None
        except Exception:
            pw = None
        if pw is not None and (pw is widget or pw.isAncestorOf(widget)):
            return value
    results = getattr(window, '_visualResultsPage', None)
    try:
        if results is not None and results.isCreated() and results.widget.isAncestorOf(widget):
            return 'results'
    except Exception:
        pass
    return None


def _menu_value(page):
    """A navigator value for ``page`` (a MenuItem name such as 'MENU_SETUP_GENERAL', a value, or None)."""
    if page is None or page == '':
        return None
    if isinstance(page, int):
        return page
    try:
        from foamflow.view.main_window.navigator_view import MenuItem
        name = str(page).rsplit('/', 1)[-1]
        return MenuItem[name].value if name in MenuItem.__members__ else None
    except Exception:
        return None


def open_page_quietly(window, value) -> bool:
    """Show the page ``value`` (a navigator value, or 'results') without the page-change save: the Outline row is
    highlighted with its signal held and the page is loaded directly, so the show never writes the store."""
    if window is None or value is None:
        return False
    try:
        if value == 'results':
            current = window._contentView.currentPage()
            page = window._visualResultsPage
            if not (page.isCreated() and current is page.widget):
                window._resultsController()
            return True
        categories = getattr(window, '_resultsMenuCategories', {}) or {}
        if value in categories:
            window._resultsController(categories[value])
            return True
        nav = window._navigatorView
        page = window._menuPages.get(value)
        if page is not None and page.isCreated() and window._contentView.currentPage() is page.widget:
            return True
        row = nav._menu.get(value)
        if row is not None and row.isDisabled():
            return False
        if row is not None:
            nav._suppressMenuEmit = True
            try:
                nav._view.setCurrentItem(row)
            finally:
                nav._suppressMenuEmit = False
            nav._lastMenuType = value
            nav._routedMenu = value
        window._loadForm(value)
        return True
    except Exception:
        logger.debug('show steps: could not open page %r', value, exc_info=True)
        return False


def _locator_page(op_id: str, params: dict):
    try:
        from . import locator              # lane A; absent: no page from the locator
    except ImportError:
        return None
    try:
        target = locator.page_of(op_id, params or {})
    except Exception:
        logger.debug('show steps: locator.page_of failed for %s', op_id, exc_info=True)
        return None
    return getattr(target, 'page', None) if target is not None else None


def _is_results_op(op_id: str) -> bool:
    return op_id.startswith(('results.', 'workspace.'))


# the main window's menu action of an operation whose coverage row names no usable control (live check
# 2026-12-20: window.project.save_as had only its shortcut text; mesh.import.run listed every importer).
# {op id: action attribute on MainWindow._ui, or (parameter, {value: attribute})}
MENU_ACTIONS = {
    'window.project.save': 'actionSave', 'window.project.save_as': 'actionSaveAs',
    'window.project.open': 'actionOpenProject', 'window.project.new': 'actionNewProject',
    'window.project.close': 'actionCloseProject', 'parallel.environment.set': 'actionParallelEnvironment',
    'window.terminal.open': 'actionTerminal',
    'mesh.import.run': ('format', {'foammesh': 'actionFoamMesh', 'openfoam': 'actionOpenFoam',
                                   'polymeshes': 'actionMultiplePolyMesh', 'fluent': 'actionFluent',
                                   'starccm': 'actionStarCCM', 'gmsh': 'actionGmsh', 'ideas': 'actionIdeas',
                                   'plot3d': 'actionNasaPlot3d'}),
}


def menu_action(window, op_id: str, params: Optional[dict] = None):
    """The QAction of :data:`MENU_ACTIONS` for this call, or None."""
    spec = MENU_ACTIONS.get(op_id)
    if isinstance(spec, tuple):
        param, by_value = spec
        spec = by_value.get(str((params or {}).get(param) or ''))
    if not spec or window is None:
        return None
    from PySide6.QtGui import QAction
    for holder in (getattr(window, '_ui', None), window):
        action = getattr(holder, spec, None) if holder is not None else None
        if isinstance(action, QAction) and _alive(action):
            return action
    return None


def menu_title_rect(window, action):
    """(menu bar, rectangle of the menu-bar title whose menu holds ``action``), or (None, None)."""
    from PySide6.QtWidgets import QMenu, QMenuBar
    try:
        todo, seen = list(action.associatedObjects()), set()
    except Exception:
        return None, None
    while todo:
        menu = todo.pop(0)
        if not isinstance(menu, QMenu) or id(menu) in seen:
            continue
        seen.add(id(menu))
        title = menu.menuAction()
        for holder in title.associatedObjects():
            if isinstance(holder, QMenuBar) and _visible(holder):
                rect = holder.actionGeometry(title)
                return (holder, rect) if rect.isValid() else (None, None)
            if isinstance(holder, QMenu):
                todo.append(holder)
    return None, None


def outline_menu(window, action):
    """Outline the menu-bar title (File, Mesh, ...) that holds ``action``: the show's outline frame, mouse
    clicks pass through, no menu is opened. Answers the frame (``entry.unflash`` removes it) or None."""
    from PySide6.QtCore import QPoint, Qt
    from PySide6.QtWidgets import QFrame
    from . import entry
    bar, rect = menu_title_rect(window, action)
    if bar is None:
        return None
    top = bar.window()
    frame = QFrame(top)
    frame.setObjectName(entry.FLASH_NAME)
    frame.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
    frame.setFocusPolicy(Qt.FocusPolicy.NoFocus)
    frame.setStyleSheet(entry.FLASH_STYLE)
    origin = bar.mapTo(top, rect.topLeft())
    frame.setGeometry(origin.x() - 2, origin.y() - 2, rect.width() + 4, rect.height() + 4)
    frame.show()
    frame.raise_()
    return frame


async def reveal_button(window, op_id: str, params: Optional[dict] = None, coverage: Optional[dict] = None):
    """Find the button for ``op_id``, open its page (quietly) and scroll it into view; returns the widget to flash
    or None."""
    target = menu_action(window, op_id, params) or find_button(window, op_id, coverage)
    widget = _flash_widget(target) if target is not None else None
    if widget is None:
        value = _owner_page(window, target) if target is not None and not hasattr(target, 'associatedObjects') \
            else None
        if value is None:
            value = _menu_value(_locator_page(op_id, params or {}))
        if value is None and _is_results_op(op_id):
            value = 'results'
        if value is not None and open_page_quietly(window, value):
            await asyncio.sleep(0)            # let the page lay out
            target = find_button(window, op_id, coverage)
            widget = _flash_widget(target) if target is not None else None
    if widget is not None:
        _scroll_into_view(widget)
    return widget


# ------------------------------------------------------------------------------------------------ run + hold
async def _run(run_coro):
    """Await the real execute exactly once (a coroutine, an awaitable, or a callable returning either)."""
    value = run_coro() if callable(run_coro) and not inspect.isawaitable(run_coro) else run_coro
    if inspect.isawaitable(value):
        return await value
    return value


async def hold(seconds: float) -> None:
    """Hold the shown step: a timer wait on the GUI loop, never a blocking sleep."""
    if seconds and seconds > 0:
        await asyncio.sleep(float(seconds))


async def show_action(window, op, params, run_coro, seconds):
    """§3.2 item 5: flash the button that does ``op``, await ``run_coro`` (the real execute; a long-running
    operation hands back its job at once, which shows its own progress), then hold the result for ``seconds``.
    Returns ``run_coro``'s result. No button found: run, then hold. A read is never held."""
    seconds = max(0.0, float(seconds or 0))
    if seconds <= 0 or kind_of(op) == 'read':
        return await _run(run_coro)
    try:
        widget = await reveal_button(window, _op_id(op), params)
    except Exception:
        logger.debug('show steps: button not shown for %s', _op_id(op), exc_info=True)
        widget = None
    frame = None
    if widget is None:
        # a menu command with no button (File > Save As, Mesh > Import > FoamMesh): its menu title is outlined
        # through the run and the hold
        try:
            action = menu_action(window, _op_id(op), params)
            if action is None:
                from PySide6.QtGui import QAction
                found = find_button(window, _op_id(op))
                action = found if isinstance(found, QAction) else None
            frame = outline_menu(window, action) if action is not None else None
        except Exception:
            logger.debug('show steps: menu not outlined for %s', _op_id(op), exc_info=True)
            frame = None
        if frame is None:
            # no button and no menu: at least the place the result shows (results.scaffolds.create -> Results >
            # Surfaces; live check 2026-12-20 held the Run page)
            bring_into_view(window, _op_id(op))
    if widget is not None:
        try:
            frame = await flash_outlined(widget, seconds)
        except Exception:
            logger.debug('show steps: flash failed for %s', _op_id(op), exc_info=True)
    try:
        result = reveal_created(window, _op_id(op), await _run(run_coro))
        await hold(seconds)
    finally:
        if frame is not None:
            from . import entry
            entry.unflash(frame)
    return result


# ------------------------------------------------------------------------------------------------ graphics
_RESULTS_CATEGORY_BY_PREFIX = (
    (('results.graphics.', 'results.graphic_edit.', 'workspace.graphic.', 'workspace.graphic_editor.'), 'GRAPHICS'),
    (('results.scenes.', 'workspace.scene.'), 'SCENES'),
    (('workspace.display_state.',), 'DISPLAY_STATES'),
    (('results.surfaces.', 'results.sections.', 'results.scaffolds.', 'workspace.surface.'), 'SURFACES'),
    (('workspace.view_setting.',), 'VIEW_SETTINGS'),
)
_VIEWPORT_PREFIXES = ('viewport.', 'workspace.mesh_display.', 'results.graphic_view.', 'workspace.tree.eye.')


def _open_results_category(window, category) -> bool:
    """Open the Results outline row of ``category`` (Surfaces, Graphics, ...) the way a person's click shows it:
    the row highlighted, the page title and the workspace category changed; without the navigator's save-on-leave
    (the show writes nothing). Live check 2026-12-20: results.scaffolds.create / results.graphics.create held the
    Run page, its title and outline row, because the Results workspace was already the current pane.
    True when the row was found (and is now shown)."""
    if category is None:
        return False
    values = [v for v, c in (getattr(window, '_resultsMenuCategories', None) or {}).items() if c == category]
    nav = getattr(window, '_navigatorView', None)
    if not values or nav is None or not hasattr(window, '_loadForm'):
        return False
    value = values[0]
    row = getattr(nav, '_menu', {}).get(value)
    if row is None or row.isDisabled():
        return False
    page = getattr(window, '_visualResultsPage', None)
    content = getattr(window, '_contentView', None)
    shown = (page is not None and page.isCreated() and content is not None
             and content.currentPage() is page.widget and page.widget.activeCategory() == category
             and getattr(nav, '_lastMenuType', None) == value)
    if shown:
        return True
    nav._suppressMenuEmit = True
    try:
        nav._view.setCurrentItem(row)
    finally:
        nav._suppressMenuEmit = False
    nav._lastMenuType = value
    nav._routedMenu = value
    window._loadForm(value)
    return True


def bring_into_view(window, op_id: str) -> str:
    """Bring the place ``op_id`` draws in forward: the viewport (its dock tab) or the Results workspace (its
    category). Never takes the keyboard focus and never saves a page. Returns 'viewport', 'results' or ''."""
    if window is None:
        return ''
    try:
        if op_id.startswith(_VIEWPORT_PREFIXES):
            host = window.resultsViewportHost() if hasattr(window, 'resultsViewportHost') else None
            if host is None or not host.isVisible():
                if hasattr(window, 'showRendering'):
                    window.showRendering()
            return 'viewport'
        for prefixes, name in _RESULTS_CATEGORY_BY_PREFIX:
            if op_id.startswith(prefixes):
                from foamflow.view.results.workspace.results_object import ResultsCategory
                category = getattr(ResultsCategory, name, None)
                if _open_results_category(window, category):
                    return 'results'
                page = getattr(window, '_visualResultsPage', None)
                current = window._contentView.currentPage() if hasattr(window, '_contentView') else None
                if page is not None and page.isCreated() and current is page.widget:
                    if category is not None and page.widget.activeCategory() != category:
                        page.widget.setActiveCategory(category)
                    return 'results'
                window._resultsController(category)
                return 'results'
    except Exception:
        logger.debug('show steps: could not bring %s into view', op_id, exc_info=True)
    return ''


def request_render(window) -> bool:
    """Ask the viewport to draw now (the canvas's own ``refresh``). True when a view was asked."""
    asked = False
    for getter in ('renderingView', 'resultsViewportHost'):
        try:
            obj = getattr(window, getter)() if hasattr(window, getter) else None
        except Exception:
            obj = None
        if obj is not None and getter == 'resultsViewportHost' and hasattr(obj, 'currentView'):
            try:
                obj = obj.currentView()
            except Exception:
                obj = None
        if obj is not None and hasattr(obj, 'refresh'):
            try:
                obj.refresh()
                asked = True
            except Exception:
                logger.debug('show steps: refresh failed on %s', getter, exc_info=True)
            break
    return asked


FRAME_SECONDS = 0.02            # one paint of the viewport before the hold starts


async def show_graphics(window, op, params, run_coro, seconds):
    """§3.2 item 6: bring the Results workspace / viewport forward, await ``run_coro``, let the viewport draw
    (a render request, then one frame on the GUI loop), then hold ``seconds``. Returns ``run_coro``'s result."""
    seconds = max(0.0, float(seconds or 0))
    if seconds <= 0 or kind_of(op) == 'read':
        return await _run(run_coro)
    bring_into_view(window, _op_id(op))
    result = reveal_created(window, _op_id(op), await _run(run_coro))
    request_render(window)
    await asyncio.sleep(FRAME_SECONDS)
    await hold(seconds)
    return result


# ------------------------------------------------------------------------------------------------ created object
# Live check 2026-12-20 (run6): results.scaffolds.create held the Surfaces page with its Planes folder closed and
# the new plane neither shown nor selected: the outline takes a scaffold made through the API in only at its next
# refresh (graphics.create is refreshed and selected by the window's own reportAdded).
# Appended at the end: the register cites the lines above.
_CREATE_VERBS = ('create', 'duplicate')


def created_uid(op_id: str, result) -> Optional[str]:
    """The id of the Results object a create / duplicate answer made (``result.id``, or ``result.object.id``)."""
    if not (_is_results_op(op_id) and op_id.rsplit('.', 1)[-1] in _CREATE_VERBS):
        return None
    if not isinstance(result, dict) or result.get('ok') is False:
        return None
    body = result.get('result', result)
    if not isinstance(body, dict):
        return None
    obj = body.get('object')
    uid = obj.get('id') if isinstance(obj, dict) else body.get('id')
    return str(uid) if isinstance(uid, str) and uid else None


def reveal_created(window, op_id: str, result):
    """Show the object ``op_id`` just created: its Results outline row selected (its folders opened) and scrolled
    into view, as the window does for a graphic it creates. Writes nothing; answers ``result`` unchanged."""
    try:
        uid = created_uid(op_id, result)
        page = getattr(window, '_visualResultsPage', None) if uid else None
        workspace = page.widget if page is not None and page.isCreated() else None
        tree = getattr(workspace, '_tree', None)
        item = tree._findItem(uid) if tree is not None and hasattr(tree, '_findItem') else None
        if item is None and tree is not None and hasattr(workspace, '_populate'):
            # the outline has not taken the object in yet (a scaffold made through the API is only added at the
            # next refresh): refresh it the way the window's reportAdded does for a graphic (reads, writes nothing)
            from uuid import UUID
            workspace._populate(selectUid=UUID(uid))
            item = tree._findItem(uid)
        if item is not None:
            if tree.currentItem() is not item:
                tree.setCurrentItem(item)
            tree.scrollToItem(item)           # opens the folders above it
    except Exception:
        logger.debug('show steps: created object not shown for %s', op_id, exc_info=True)
    return result


# ------------------------------------------------------------------------------------------------ outlined press
# Live check 2026-12-20 (run6): the pressed look alone did not show the run start: Generate & Run (the accent
# button) draws the same pressed as up, so run.generate_and_run showed nothing on its button. The button now also
# carries the show-steps outline through the run and the hold, as a menu command's title does.
async def flash_outlined(widget, seconds: float):
    """Outline ``widget`` (removed by the caller after the hold) and show it pressed; answers the outline frame
    or None."""
    from . import entry
    frame = None
    try:
        frame = entry.flash(widget)
    except Exception:
        logger.debug('show steps: button not outlined', exc_info=True)
    try:
        await flash(widget, seconds)
    except Exception:
        logger.debug('show steps: press not shown', exc_info=True)
    return frame


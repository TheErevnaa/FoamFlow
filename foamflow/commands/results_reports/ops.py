# -*- coding: utf-8 -*-
"""Operations of the Results report dialogs (work package S6-1).

Store writes:

* ``results.reports.definition_options_save`` -- what a report dialog writes
  back to its saved definition on OK and on Compute
  (``report_definition_adapter.saveReportDefinitionOptions``): the dialog's
  options merged over the held definition's, written only when they change
  (D-25), name and kind as the window holds them;
* ``results.reports.fo_report_save`` / ``results.reports.fo_report_delete`` --
  the Function Object Report dialog's Save and Delete.

Outputs (files and text, never the store): ``rows_text`` (Copy),
``rows_render`` and ``rows_export`` (Export CSV / Markdown / Text),
``case_report_*`` (the Case report page: document, export, output path,
templates).

These differ from the adapter-registered ``results.reports.set`` /
``fo_report_create`` / ``remove``: those validate the options against the
Results API schema and refuse a referenced report; the window's dialogs never
did, and the operations here keep the window's behaviour exactly.
"""
from __future__ import annotations

import importlib
import uuid as _uuid
from pathlib import Path
from typing import Optional

from ..errors import Conflict, ExecutionFailed, FieldError, NotFound, ValidationFailed
from ..operations import Operation, Param

FAMILY = 'results.reports'          # not 'results': that family is the adapters' 151 contract ops (test_app_cmd_registry)
CASE_REPORT_WRITER = 'foamflow.view.results.reports.case_report'     # QtGui: imported at call time only
CASE_REPORT_FORMATS = ('pdf', 'docx', 'md')
CASE_REPORT_EXT = {'pdf': 'pdf', 'docx': 'docx', 'md': 'md'}
FO_KEYS = ('uuid', 'name', 'functionObjectKey', 'region', 'patches', 'fields', 'expressionRefs',
           'direction', 'layerCount', 'lastValue')


# --------------------------------------------------------------------- rules (plain dicts)
def merged_definition_options(saved: Optional[dict], dialog_options: dict) -> tuple:
    """(merged, changed): the dialog's options over the saved ones (FA-A51-1:
    keys the dialog does not own stay); unchanged when the merge equals the
    saved options (D-25)."""
    saved = dict(saved or {})
    merged = {**saved, **dict(dialog_options or {})}
    return merged, merged != saved


def fo_report_refusals(report: dict, mode: str) -> list:
    """Shape rules of a function-object report (FieldError items; [] when fine).

    The window's own required-input checks (fields a function object needs,
    patches, region mix, readable fieldMinMax fields) run in the dialog before
    it calls ``fo_report_save``; they read widgets and stay there."""
    out = []
    unknown = sorted(set(report) - set(FO_KEYS))
    for k in unknown:
        out.append(FieldError(k, 'unknown_field', f'{k} is not a function-object report field'))
    if not str(report.get('functionObjectKey') or '').strip():
        out.append(FieldError('functionObjectKey', 'missing', 'a function object key is required'))
    if mode == 'update' and not report.get('uuid'):
        out.append(FieldError('uuid', 'missing', 'updating a report needs its uuid'))
    if report.get('uuid'):
        try:
            _uuid.UUID(str(report['uuid']))
        except ValueError:
            out.append(FieldError('uuid', 'wrong_type', 'uuid must be a uuid'))
    direction = report.get('direction', [1.0, 0.0, 0.0])
    try:
        ok = len(direction) == 3 and all(float(v) == float(v) for v in direction) \
            and not any(isinstance(v, bool) for v in direction)
    except (TypeError, ValueError):
        ok = False
    if not ok:
        out.append(FieldError('direction', 'wrong_type', 'direction must be 3 numbers'))
    layers = report.get('layerCount', 3)
    if isinstance(layers, bool) or not isinstance(layers, int):
        out.append(FieldError('layerCount', 'not_an_integer', 'layerCount must be a whole number'))
    elif layers < 1:
        out.append(FieldError('layerCount', 'out_of_range', 'layerCount must be at least 1'))
    for k in ('patches', 'fields', 'expressionRefs'):
        v = report.get(k, [])
        if not isinstance(v, (list, tuple)) or not all(isinstance(x, (str, int)) for x in v):
            out.append(FieldError(k, 'wrong_type', f'{k} must be a list of names'))
    return out


# --------------------------------------------------------------------- store writes
def definition_options_save(definition: dict, options: Optional[dict] = None, force: bool = False) -> dict:
    """Write the dialog's options to the saved definition (the adapter's save).

    ``force``: write even when the merge equals ``definition.options`` -- the
    window has already compared with what it held (D-25) and merged."""
    from foamflow.base.report.report import DuplicateReportName, ReportDefinition, ReportManager
    errors = [FieldError(k, 'missing', f'definition.{k} is required') for k in ('uuid', 'name', 'kind')
              if k not in (definition or {})]
    if errors:
        raise ValidationFailed(errors=errors)
    try:
        uid = _uuid.UUID(str(definition['uuid']))
    except ValueError:
        raise ValidationFailed(errors=[FieldError('definition.uuid', 'wrong_type', 'uuid must be a uuid')])
    merged, changed = merged_definition_options(definition.get('options'), options)
    if not changed and not force:
        return {'changed': False, 'options': merged}
    held = ReportDefinition(uuid=uid, name=definition['name'], kind=definition['kind'], options=merged)
    try:
        ReportManager.updateReportDefinition(held)
    except DuplicateReportName as exc:
        raise Conflict(str(exc), cause=exc, reason='duplicate_name') from exc
    return {'changed': True, 'options': merged}


def _fo_config(report: dict):
    from foamflow.base.report.report import FunctionObjectReportConfiguration
    from foamflow.base.xml_helper import Vector
    from foamflow_core.pfloat import PFloat
    key = report.get('functionObjectKey')
    if report.get('uuid'):
        cfg = FunctionObjectReportConfiguration(uuid=_uuid.UUID(str(report['uuid'])), name='',
                                                functionObjectKey=key)
    else:
        cfg = FunctionObjectReportConfiguration.new(key)
    from foamflow.base.report.report import ReportManager
    cfg.name = str(report.get('name') or '').strip() or ReportManager.newName()
    cfg.functionObjectKey = key
    cfg.region = report.get('region')
    cfg.patches = list(report.get('patches', []))          # boundary ids as the caller gives them
    cfg.fields = [f for f in report.get('fields', []) if f]
    cfg.expressionRefs = list(report.get('expressionRefs', []))
    cfg.direction = Vector(*(PFloat(str(float(item))) for item in report.get('direction', [1.0, 0.0, 0.0])))
    cfg.layerCount = int(report.get('layerCount', 3))
    cfg.lastValue = str(report.get('lastValue') or '')
    return cfg


def fo_report_save(report: dict, mode: str = 'add') -> dict:
    """Add a new function-object report or replace a saved one (the dialog's Save).

    ``report``: uuid (none for a new one), name (blank: a generated
    ``function-report-N``), functionObjectKey, region, patches (boundary ids),
    fields, expressionRefs (expression uuids), direction (3 numbers),
    layerCount, lastValue."""
    from foamflow.base.report.report import DuplicateReportName, ReportManager
    report = dict(report or {})
    errors = fo_report_refusals(report, mode)
    if errors:
        raise ValidationFailed(errors=errors)
    cfg = _fo_config(report)
    try:
        if mode == 'add':
            ReportManager.addFunctionObjectReport(cfg)
        else:
            ReportManager.updateFunctionObjectReport(cfg)
    except DuplicateReportName as exc:
        raise Conflict(str(exc), cause=exc, reason='duplicate_name') from exc
    return {'uuid': str(cfg.uuid), 'name': cfg.name, 'mode': mode}


def fo_report_delete(report_id: str) -> dict:
    """Remove a saved function-object report (the dialog's Delete; the window asks nothing)."""
    from foamflow.base.report.report import ReportManager
    try:
        uid = _uuid.UUID(str(report_id))
    except ValueError:
        raise ValidationFailed(errors=[FieldError('report_id', 'wrong_type', 'report_id must be a uuid')])
    if not any(r.uuid == uid for r in ReportManager.getFunctionObjectReports()):
        raise NotFound(f'no function-object report {report_id}', reason='unknown_report', id=str(report_id))
    ReportManager.removeFunctionObjectReport(uid)
    return {'removed': str(uid)}


# --------------------------------------------------------------------- rows (Copy / Export)
def _rows_check(headers, rows):
    errors = []
    if not isinstance(headers, (list, tuple)):
        errors.append(FieldError('headers', 'wrong_type', 'headers must be a list'))
    if not isinstance(rows, (list, tuple)) or not all(isinstance(r, (list, tuple)) for r in rows):
        errors.append(FieldError('rows', 'wrong_type', 'rows must be a list of lists'))
    if errors:
        raise ValidationFailed(errors=errors)


def rows_text(headers: list, rows: list, sep: str = '\t') -> str:
    """The text Copy puts on the clipboard."""
    from .rows import copyText
    _rows_check(headers, rows)
    return copyText(headers, rows, sep)


def _export_options(headers, rows, options):
    from .rows import complete_options, export_options_refusals
    _rows_check(headers, rows)
    o = complete_options(options, len(headers))
    refusals = export_options_refusals(o, len(headers))
    if refusals:
        raise ValidationFailed(errors=[FieldError(f'options.{k}', c, m) for k, c, m in refusals])
    return o


def rows_render(headers: list, rows: list, options: Optional[dict] = None, existing_size: int = 0) -> str:
    """The text an export writes (``existing_size`` > 0 with ``append``: the appended part)."""
    from .rows import renderExport
    o = _export_options(headers, rows, options)
    try:
        return renderExport(headers, rows, o, existing_size)
    except ValueError as exc:
        raise ValidationFailed(str(exc), errors=[FieldError('options.delimiter', 'schema_refused', str(exc),
                                                            cause=exc)], cause=exc) from exc


def rows_export(path: str, headers: list, rows: list, options: Optional[dict] = None) -> dict:
    """Write the table to ``path`` (CSV, Markdown or text; append or replace)."""
    from .rows import writeExport
    o = _export_options(headers, rows, options)
    try:
        writeExport(Path(path), headers, rows, o)
    except ValueError as exc:
        raise ValidationFailed(str(exc), errors=[FieldError('options.delimiter', 'schema_refused', str(exc),
                                                            cause=exc)], cause=exc) from exc
    except OSError as exc:
        raise ExecutionFailed(f'the export was not written: {exc}', cause=exc, reason='os_error',
                              path=str(path)) from exc
    return {'path': str(Path(path)), 'bytes': Path(path).stat().st_size}


# --------------------------------------------------------------------- case report
def _image_refs(images):
    if images is None:
        return None
    from foamflow.services import case_report_data as D
    out = []
    for item in images:
        if isinstance(item, dict):
            out.append(D.ImageRef(str(item.get('caption', '')), str(item.get('path', ''))))
        else:
            out.append(item)
    return out


def _case_dir(case_dir):
    """null: the open case; '' : no case (the page with no case open); else the folder."""
    from foamflow.services import case_report_data as D
    if case_dir is None:
        return D.defaultCaseDir()
    return Path(case_dir) if case_dir else None


def case_report_document(case_dir: Optional[str] = None, title: str = 'Case report', author: str = '',
                         organisation: str = '', notes: str = '', sections: Optional[list] = None,
                         images: Optional[list] = None, reader=None):
    """The case report document (sections, tables, images) the page builds.

    ``images``: [] for none, null for the case's ``images/`` folder, or a
    list of {caption, path}. ``reader``: in-process only (a CoreDBReader);
    default the open project's."""
    from foamflow.services import case_report_data as D
    if reader is None:
        from foamflow.coredb.coredb_reader import CoreDBReader
        reader = CoreDBReader()
    if sections is not None:
        unknown = [s for s in sections if s not in D.SECTION_KEYS]
        if unknown:
            raise ValidationFailed(errors=[FieldError('sections', 'not_a_choice',
                                                      f'unknown sections {unknown}; one of {D.SECTION_KEYS}')])
    return D.build(_case_dir(case_dir), reader, title=title or 'Case report', author=author,
                   organisation=organisation, notes=notes, sections=sections, images=_image_refs(images))


def case_report_output_path(format: str = 'pdf', folder: str = '', name: str = '',
                            case_dir: Optional[str] = None) -> str:
    """The file the Export button writes ("Will write")."""
    from foamflow.services import case_report_data as D
    if format not in CASE_REPORT_FORMATS:
        raise ValidationFailed(errors=[FieldError('format', 'not_a_choice', f'format must be one of {CASE_REPORT_FORMATS}')])
    case = _case_dir(case_dir)
    base = Path(folder.strip()) if folder and folder.strip() else D.defaultReportFolder(case)
    return str(base / f'{D.expandName(name, case, None)}.{CASE_REPORT_EXT[format]}')


def case_report_export(path: str, format: str = 'pdf', paper: str = 'A4', case_dir: Optional[str] = None,
                       title: str = 'Case report', author: str = '', organisation: str = '', notes: str = '',
                       sections: Optional[list] = None, images: Optional[list] = None, reader=None) -> dict:
    """Build the document and write it to ``path`` (the folder is created)."""
    import os
    if format not in CASE_REPORT_FORMATS:
        raise ValidationFailed(errors=[FieldError('format', 'not_a_choice', f'format must be one of {CASE_REPORT_FORMATS}')])
    target = Path(path)
    try:
        os.makedirs(target.parent, exist_ok=True)
        doc = case_report_document(case_dir, title, author, organisation, notes, sections, images, reader)
        importlib.import_module(CASE_REPORT_WRITER).writeReport(doc, format, target, paper)
    except ValidationFailed:
        raise
    except OSError as exc:              # the file or its folder (SH-008: one reason for a file failure)
        raise ExecutionFailed(str(exc), cause=exc, reason='os_error', path=str(target)) from exc
    except Exception as exc:
        raise ExecutionFailed(str(exc), cause=exc, reason='export_failed', path=str(target)) from exc
    return {'path': str(target), 'sections': len(doc.sections)}


def _store(store_path):
    from .templates import TemplateStore
    return TemplateStore(store_path)


def case_report_templates(store_path: Optional[str] = None) -> list:
    """Names of the saved case-report templates (user-level, offered for every case)."""
    return _store(store_path).names()


def case_report_template_get(name: str, store_path: Optional[str] = None) -> dict:
    choices = _store(store_path).choices(name)
    if choices is None:
        raise NotFound(f'no case-report template {name!r}', reason='unknown_template', name=name)
    return choices


def case_report_template_save(name: str, choices: dict, store_path: Optional[str] = None) -> dict:
    """Save the page's choices as a template (the name is stripped; blank is refused)."""
    if not str(name or '').strip():
        raise ValidationFailed(errors=[FieldError('name', 'empty', 'a template needs a name')])
    try:
        path = _store(store_path).save(name, choices)
    except OSError as exc:
        where = exc.filename if exc.filename is not None else (store_path or '')
        raise ExecutionFailed(str(exc), cause=exc, reason='os_error', path=str(where)) from exc
    return {'path': str(path), 'name': str(name).strip()}


# --------------------------------------------------------------------- registration
_ROW_ERRORS = ('validation_failed',)
DEFINITION_SCHEMA = 'object {uuid: string, name: string, kind: string, options: object}'
FO_REPORT_SCHEMA = ('object {uuid?: string, name: string, functionObjectKey: string, region: string, '
                    'patches: [string], fields: [string], expressionRefs: [string], direction: [number x3], '
                    'layerCount: integer >= 1, lastValue?: string}')
CASE_ARGS = (
    Param('case_dir', 'string', required=False, nullable=True, kind='path',
          description="the case folder; null = the open case; '' = no case"),
    Param('title', 'string', required=False, default='Case report', description='the report title'),
    Param('author', 'string', required=False, default='', description='the author line'),
    Param('organisation', 'string', required=False, default='', description='the organisation line'),
    Param('notes', 'string', required=False, default='', description='free text for the notes section'),
    Param('sections', 'array', required=False, nullable=True,
          description='section keys (case_report_data.SECTION_KEYS); null = every section'),
    Param('images', 'array', required=False, nullable=True,
          description="[] none; null the case's images/ folder; or [{caption, path}]"),
    Param('reader', 'any', required=False, nullable=True,
          schema={'type': 'null', 'x-in-process': True,
                  'description': 'in-process only: a CoreDBReader (over JSON: null, the open project)'},
          description='in-process only: a CoreDBReader; default the open project'),
)


def operations() -> list:
    return [
        Operation('results.reports.definition_options_save', FAMILY, definition_options_save,
                  (Param('definition', 'object', description=DEFINITION_SCHEMA + ' (as the window holds it)'),
                   Param('options', 'object', required=False, nullable=True,
                         description="the dialog's options (reportDefinitionOptions), merged over definition.options"),
                   Param('force', 'boolean', required=False, default=False,
                         description='write even when the merge equals definition.options')),
                  result='object', errors=('no_case', 'validation_failed', 'conflict', 'persistence_failed'),
                  description='edit: write a report dialog\'s options to its saved definition '
                              '(merged; nothing written when unchanged). Result {changed: boolean, options: object}',
                  writes=True, transaction='command', source='view.results.reports.report_definition_adapter'),
        Operation('results.reports.fo_report_save', FAMILY, fo_report_save,
                  (Param('report', 'object', description=FO_REPORT_SCHEMA),
                   Param('mode', 'string', required=False, default='add', choices=('add', 'update'),
                         description='add: a new report; update: replace the saved report with report.uuid')),
                  result='object', errors=('no_case', 'validation_failed', 'conflict', 'persistence_failed'),
                  description='edit: the Function Object Report Save (add or replace). '
                              'Result {uuid: string, name: string, mode: string}',
                  writes=True, transaction='command',
                  source='view.results.reports.function_object_report_dialog._saveReport'),
        Operation('results.reports.fo_report_delete', FAMILY, fo_report_delete,
                  (Param('report_id', 'string', description='the report uuid'),),
                  result='object', errors=('no_case', 'validation_failed', 'not_found', 'persistence_failed'),
                  description='edit: the Function Object Report Delete. Result {removed: string}',
                  writes=True, destructive=True, plan_op='results.reports.references', transaction='command',
                  source='view.results.reports.function_object_report_dialog._deleteReport'),
        Operation('results.reports.rows_text', FAMILY, rows_text,
                  (Param('headers', 'array', description='the column headings'),
                   Param('rows', 'array', description='list of rows (lists)'),
                   Param('sep', 'string', required=False, default='\t', description='the column separator')),
                  result='string', errors=_ROW_ERRORS, needs_case=False,
                  description='query: the text Copy puts on the clipboard (numbers at 9 significant digits)',
                  source='view.results.reports.report_export.copyRows'),
        Operation('results.reports.rows_render', FAMILY, rows_render,
                  (Param('headers', 'array', description='the column headings'),
                   Param('rows', 'array', description='list of rows (lists)'),
                   Param('options', 'object', required=False, nullable=True,
                         description='kind csv|md|txt, headers, units, columns [int], rowScope all|nonempty|range, '
                                     'rowStart, rowEnd (0-based), append, delimiter (1 char), precision 1..16'),
                   Param('existing_size', 'integer', required=False, default=0,
                         description='size in bytes of the file appended to; 0: a new file')),
                  result='string', errors=_ROW_ERRORS, needs_case=False,
                  description='query: the text an export writes', source='view.results.reports.report_export'),
        Operation('results.reports.rows_export', FAMILY, rows_export,
                  (Param('path', 'string', kind='path_out', description='the file to write'),
                   Param('headers', 'array', description='the column headings'),
                   Param('rows', 'array', description='list of rows (lists)'),
                   Param('options', 'object', required=False, nullable=True,
                         description='as results.reports.rows_render')),
                  result='object', errors=('validation_failed', 'execution_failed'), reads=False, needs_case=False,
                  description='output: Export CSV / Markdown / Text of a report table. Result {path, bytes}',
                  source='view.results.reports.report_export.exportRows'),
        Operation('results.reports.case_report_document', FAMILY, case_report_document, CASE_ARGS,
                  result='object', errors=('validation_failed',), needs_case=False,
                  description='query: the case report document (title, sections with blocks) the Preview shows',
                  source='view.results.reports.case_report_widget.buildDocument'),
        Operation('results.reports.case_report_output_path', FAMILY, case_report_output_path,
                  (Param('format', 'string', required=False, default='pdf', choices=CASE_REPORT_FORMATS,
                         description='the file format'),
                   Param('folder', 'string', required=False, default='', kind='path_out',
                         description="the output folder; blank = the case's default report folder"),
                   Param('name', 'string', required=False, default='',
                         description='file name pattern ({case}, {date}); blank = the default pattern'),
                   Param('case_dir', 'string', required=False, nullable=True, kind='path',
                         description="the case folder; null = the open case; '' = no case")),
                  result='string', errors=('validation_failed',), needs_case=False,
                  description='query: the file Export writes ("Will write")',
                  source='view.results.reports.case_report_widget.outputPath'),
        Operation('results.reports.case_report_export', FAMILY, case_report_export,
                  (Param('path', 'string', kind='path_out', description='the file to write (its folder is created)'),
                   Param('format', 'string', required=False, default='pdf', choices=CASE_REPORT_FORMATS,
                         description='the file format'),
                   Param('paper', 'string', required=False, default='A4', description='PDF only'),) + CASE_ARGS,
                  result='object', errors=('validation_failed', 'execution_failed'), needs_case=False,
                  description='output: write the case report (PDF, DOCX or Markdown). Result {path, sections}',
                  source='view.results.reports.case_report_widget.exportReport'),
        Operation('results.reports.case_report_templates', FAMILY, case_report_templates,
                  (Param('store_path', 'string', required=False, nullable=True, kind='path',
                         description='the template file; default the user-level store'),),
                  result='array', errors=('validation_failed', 'execution_failed'), needs_case=False,
                  description='query: saved case-report template names',
                  source='view.results.reports.case_report_widget.templateNames'),
        Operation('results.reports.case_report_template_get', FAMILY, case_report_template_get,
                  (Param('name', 'string', description='a saved template name'),
                   Param('store_path', 'string', required=False, nullable=True, kind='path',
                         description='the template file; default the user-level store')),
                  result='object', errors=('validation_failed', 'not_found', 'execution_failed'), needs_case=False,
                  description='query: the choices a template applies',
                  source='view.results.reports.case_report_widget.applyTemplate'),
        Operation('results.reports.case_report_template_save', FAMILY, case_report_template_save,
                  (Param('name', 'string', description='the template name (stripped; blank is refused)'),
                   Param('choices', 'object',
                                                  description='title, author, org, notes, sections, format, paper, '
                                                              'folder, name, media, open'),
                   Param('store_path', 'string', required=False, nullable=True, kind='path_out',
                         description='the template file; default the user-level store')),
                  result='object', errors=('validation_failed', 'execution_failed'), reads=False, needs_case=False,
                  description='output: save the page choices as a user-level template. Result {path, name}',
                  source='view.results.reports.case_report_widget.saveTemplate'),
    ]


__all__ = ['operations', 'merged_definition_options', 'fo_report_refusals', 'definition_options_save',
           'fo_report_save', 'fo_report_delete', 'rows_text', 'rows_render', 'rows_export',
           'case_report_document', 'case_report_export', 'case_report_output_path', 'case_report_templates',
           'case_report_template_get', 'case_report_template_save']

# Control names: the dialogs' controls are ``options`` keys -- wallShearStress
# (collateral fields), liftDirectionX/Y/Z (liftDirectionY is ``liftY``) and
# dragDirectionX/Y/Z (force report), fieldComponent (volume and point reports).


# --------------------------------------------------------------------- FF-0452 (T6-F3)
# Saved plots into the case report as figures drawn at build time. Until now a plot
# reached the case report only as an image file someone had exported from Images first
# (case_report_data.imagesFromItems names the rest "not embedded"). This operation draws
# the saved plots it is given through results.plots.export_image -- the one plot
# generator (_plot_frames.build_figure), operation to operation -- and answers the
# figures in the ``images`` form case_report_document / case_report_export take. Which
# saved plots the Case report page hands it is the owner's question S4 Q4 (all, the
# ones ticked in Images, or a per-plot flag); the operation takes an explicit list, so
# it serves any answer. Appended at the module tail (FF-H712).
CASE_REPORT_FIGURES_FOLDER = ('reports', 'figures')


def _figure_file_name(name: str, taken: set) -> str:
    from foamflow.services import case_report_data as D
    stem = D._UNSAFE.sub('_', str(name or '')).strip(' .') or 'plot'
    out, n = stem, 2
    while out.lower() in taken:
        out, n = f'{stem}_{n}', n + 1
    taken.add(out.lower())
    return out + '.png'


def case_report_figures(plots: list, folder: str = '', time=None, case_dir: Optional[str] = None):
    """Draw saved plots as PNG figures for the case report (a job).

    ``plots``: saved plot uuids (or names), in report order. ``folder``: where the
    figures go; blank = ``<case>/reports/figures``. ``time``: as
    results.plots.export_image (null: each plot's own time choice). Result:
    ``[{caption, path, plot}]`` -- the caption is the plot's name; pass the list
    (or its {caption, path}) as ``images`` to case_report_document / case_report_export."""
    from ..session import current
    if not isinstance(plots, (list, tuple)) or not all(isinstance(p, str) and p.strip() for p in plots):
        raise ValidationFailed(errors=[FieldError('plots', 'wrong_type', 'a list of saved plot ids or names')])
    sess = current()
    records = sess.call('results.plots.list', {}) or []
    by_id = {str(r.get('id')): r for r in records}
    by_name = {str(r.get('name')): r for r in records}
    wanted, missing = [], []
    for p in plots:
        rec = by_id.get(p.strip()) or by_name.get(p.strip())
        if rec is None:
            missing.append(p)
        else:
            wanted.append(rec)
    if missing:
        raise NotFound(f'no saved plot {", ".join(missing)}', reason='plot', plots=list(missing))
    if folder and folder.strip():
        target = Path(folder.strip())
    else:
        case = _case_dir(case_dir)
        if case is None:
            raise ValidationFailed(errors=[FieldError(
                'folder', 'missing', 'no case folder is open: name the folder the figures are written to')])
        target = Path(case).joinpath(*CASE_REPORT_FIGURES_FOLDER)
    taken: set = set()
    jobs = [(str(r['id']), str(r.get('name') or ''), target / _figure_file_name(r.get('name'), taken))
            for r in wanted]

    async def draw():
        import os
        try:
            os.makedirs(target, exist_ok=True)
        except OSError as exc:
            raise ExecutionFailed(str(exc), cause=exc, reason='os_error', path=str(target)) from exc
        out = []
        for plot_id, caption, path in jobs:
            params = {'id_or_data': plot_id, 'path': str(path), 'fmt': 'png'}
            if time is not None:
                params['time'] = time
            receipt = await sess.call_async('results.plots.export_image', params)
            written = (receipt or {}).get('path') if isinstance(receipt, dict) else None
            out.append({'caption': caption, 'path': str(written or path), 'plot': plot_id})
        return out
    return draw()


_operations_without_figures = operations
_FIGURE = {'type': 'object', 'required': ['caption', 'path', 'plot'],
           'properties': {'caption': {'type': 'string', 'description': "the plot's name"},
                          'path': {'type': 'string', 'description': 'the PNG written'},
                          'plot': {'type': 'string', 'description': 'the saved plot uuid'}}}
_FIGURES_JOB = {'type': 'object', 'description': 'a job; its final value is described by "final"',
                'final': {'type': 'array', 'items': _FIGURE}}


def _plot_time() -> dict:
    from ..results_schemas.schemas import PLOT_TIME
    return {'anyOf': [PLOT_TIME, {'type': 'null'}], 'description': PLOT_TIME['description']}


def _operations_with_figures() -> list:
    return _operations_without_figures() + [
        Operation('results.reports.case_report_figures', FAMILY, case_report_figures,
                  (Param('plots', 'array', description='saved plot uuids (or names), in report order',
                         schema={'type': 'array', 'items': {'type': 'string', 'minLength': 1},
                                 'description': 'saved plot uuids (or names), in report order'}),
                   Param('folder', 'string', required=False, default='', kind='path_out',
                         description="where the PNG figures are written; blank = <case>/reports/figures"),
                   Param('time', 'any', required=False, nullable=True, schema=_plot_time(),
                         description="as results.plots.export_image; null = each plot's own time choice"),
                   Param('case_dir', 'string', required=False, nullable=True, kind='path',
                         description="the case folder for the default folder; null = the open case")),
                  result='job', result_schema=_FIGURES_JOB,
                  errors=('no_case', 'validation_failed', 'not_found', 'execution_failed'),
                  reads=True, writes=False, needs_case=True, long_running=True, transaction='none',
                  description='output (a job): draw saved plots through results.plots.export_image (the one '
                              'plot generator) as PNG figures for the case report. Result [{caption, path, plot}], '
                              'the images form of case_report_document / case_report_export',
                  source='services.results_api.plots.PlotsAPI.export_image'),
    ]


_operations_with_figures.__name__ = 'operations'
_operations_with_figures.__wrapped__ = _operations_without_figures
operations = _operations_with_figures
__all__ = __all__ + ['case_report_figures']

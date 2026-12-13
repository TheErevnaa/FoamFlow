# -*- coding: utf-8 -*-
"""The Quantities page of Results > Reports (S6-5 part b,
``foamflow/view/results/workspace/quantities_page.py`` with its ``_p4``
additions, and the inline forms ``quantity_forms.py`` / ``quantity_forms_p4.py``)
through the command layer.

Store writes, by value (the page's ``ProjectStore`` runs them while a project
is open):

* ``workspace.quantities.definition.add`` -- "+ New" > a type: a report
  definition (CoreDB ``/reports``) or, for a function-object report, a
  function-object report configuration, through ``ReportManager``;
* ``workspace.quantities.definition.save`` -- the definition's options as the
  inline form and the export form hold them; an unchanged report definition
  is not rewritten (D-25);
* the rename is the Results API's own ``results.reports.rename``.

Window actions are operations on the live page (provider ``quantities``,
attached by the page): the tab, New, picking a definition, a field of the
definition or export form (``set``), Include in the case report, Compute,
Copy, Export, Rename, the display unit, Show in scene, opening the classic
dialog, and the state query. The page calls them itself while a project is
open; the operations run the page's own bodies.
"""
from __future__ import annotations

import uuid as _uuid

from ..errors import Conflict, FieldError, NotFound, ValidationFailed
from ..operations import Operation, Param
from ..shell import kit

FAMILY = 'workspace'
PART = 'quantities'
KINDS = ('force', 'surface', 'volume', 'point', 'flux', 'collateral', 'functionObject', 'dpm')
FO_KEYS = ('key', 'region', 'patches', 'fields', 'expressionRefs', 'dirX', 'dirY', 'dirZ', 'layerCount')
STATE = 'workspace.quantities.state'


def store_open() -> bool:
    """A project is open (the page runs its operations only then)."""
    from foamflow.coredb import coredb
    return coredb.loaded()


# --------------------------------------------------------------------------- store writes (by value)
def write_fo(cfg, o: dict) -> None:
    """A function-object report configuration from the form's options (the
    page's ``ProjectStore._writeFo``)."""
    from foamflow.base.xml_helper import Vector
    from foamflow.services.results_api import _quantity as q
    from foamflow_core.pfloat import PFloat
    cfg.functionObjectKey = o.get('key') or cfg.functionObjectKey
    cfg.region = o.get('region') or ''
    cfg.patches = q.words(o.get('patches'))
    cfg.fields = q.words(o.get('fields'))
    cfg.expressionRefs = q.words(o.get('expressionRefs'))
    cfg.direction = Vector(*(PFloat(str(q.number(o.get(k), d)))
                             for k, d in (('dirX', 1), ('dirY', 0), ('dirZ', 0))))
    try:
        cfg.layerCount = max(1, int(float(o.get('layerCount') or 1)))
    except ValueError:
        pass


def _kind(kind):
    if kind not in KINDS:
        raise ValidationFailed(errors=[FieldError('kind', 'not_a_choice', f'one of {list(KINDS)}')])


def _duplicate(fn):
    from foamflow.base.report.report import DuplicateReportName
    try:
        return fn()
    except DuplicateReportName as exc:
        raise Conflict(str(exc), cause=exc, reason='duplicate_name') from exc


def definition_add(kind: str, name: str, options: dict) -> dict:
    from foamflow.base.report.report import FunctionObjectReportConfiguration, ReportDefinition, ReportManager
    _kind(kind)
    options = dict(options or {})
    if kind == 'functionObject':
        cfg = FunctionObjectReportConfiguration.new(options.get('key') or 'fieldAverage')
        cfg.name = name
        write_fo(cfg, options)
        _duplicate(lambda: ReportManager.addFunctionObjectReport(cfg))
        return {'uuid': str(cfg.uuid), 'name': cfg.name, 'kind': kind}
    d = ReportDefinition.new(name, kind, {k: str(v) for k, v in options.items()})
    _duplicate(lambda: ReportManager.addReportDefinition(d))
    return {'uuid': str(d.uuid), 'name': d.name, 'kind': kind}


def _uid(value):
    try:
        return _uuid.UUID(str(value))
    except ValueError:
        raise ValidationFailed(errors=[FieldError('uuid', 'wrong_type', 'uuid must be a uuid')])


def definition_save(kind: str, uuid: str, options: dict) -> dict:
    from foamflow.base.report.report import ReportManager
    _kind(kind)
    uid = _uid(uuid)
    options = dict(options or {})
    if kind == 'functionObject':
        cfg = next((c for c in ReportManager.getFunctionObjectReports() if c.uuid == uid), None)
        if cfg is None:
            raise NotFound(f'no function-object report {uuid}', field='uuid')
        write_fo(cfg, options)
        cfg.lastValue = str(options.get('lastValue') or '')
        _duplicate(lambda: ReportManager.updateFunctionObjectReport(cfg))
        return {'changed': True, 'uuid': str(uid)}
    d = next((r for r in ReportManager.getReportDefinitions() if r.uuid == uid), None)
    if d is None:
        raise NotFound(f'no report definition {uuid}', field='uuid')
    new = {k: str(v) for k, v in options.items()}
    if new == {k: str(v) for k, v in (d.options or {}).items()}:
        return {'changed': False, 'uuid': str(uid)}          # D-25: an unchanged save rewrites nothing
    d.options = new
    _duplicate(lambda: ReportManager.updateReportDefinition(d))
    return {'changed': True, 'uuid': str(uid)}


# --------------------------------------------------------------------------- window
STATE_SCHEMA = ('{tab: "case"|"qty", definitions: [{name, kind, uuid|null, on, last_value}], current: string|null, '
                'options: object|null, form_rows: [key] (rows shown), status: string, result: {time, headers, rows}'
                '|null, unit: string, units: [string], include: boolean, details: string, title: string}')
_E = ('validation_failed', 'not_found')


def operations() -> list:
    w = dict(writes=True)
    return [
        Operation('workspace.quantities.definition.add', FAMILY, definition_add,
                  (Param('kind', 'string', choices=KINDS, description='the report type'),
                   Param('name', 'string', description='the definition name'),
                   Param('options', 'object', description='the form\'s options (text values)')),
                  result='{uuid: string, name: string, kind: string}', errors=_E + ('conflict',),
                  description='"+ New" > a type: the report definition (a function-object report for '
                              'functionObject) is added to the project.',
                  reads=True, writes=True, transaction='layer', source='view.results.workspace.quantities_page'),
        Operation('workspace.quantities.definition.save', FAMILY, definition_save,
                  (Param('kind', 'string', choices=KINDS),
                   Param('uuid', 'string', description='the definition (or function-object report) uuid'),
                   Param('options', 'object', description='every option of the definition, as the forms hold '
                                                          'them; an unchanged report definition is not rewritten')),
                  result='{changed: boolean, uuid: string}', errors=_E + ('conflict',),
                  description='A form edit of the selected definition, written (also on a row switch, Rename, '
                              'Compute, Export and Include in the case report).',
                  reads=True, writes=True, transaction='layer', source='view.results.workspace.quantities_page'),
        kit.live(STATE, PART, 'state', result=STATE_SCHEMA,
                 description='query: what the Reports page shows: the tab, the definitions table, the selected '
                             'definition and its options, the rows the forms show, the status line, the result '
                             'table, the display unit, Include in the case report and the error details.'),
        kit.live('workspace.quantities.tab.set', PART, 'tab',
                 (Param('tab', 'string', choices=('case', 'qty'), description='Case report or Quantities'),),
                 result='{tab: string}', description='The Case report / Quantities tab.'),
        kit.live('workspace.quantities.new', PART, 'new',
                 (Param('kind', 'string', choices=KINDS, description='the report type'),),
                 result='{name: string|null}', errors=('validation_failed',),
                 description='"+ New" > a type: a definition with the type\'s defaults (collateral: the '
                             'available quantities; function object: the first function), selected.', **w),
        kit.live('workspace.quantities.select', PART, 'select', (Param('name', 'string'),),
                 result='{current: string}', errors=('not_found',),
                 description='Pick a definition of the table (the previous one is written first).', **w),
        kit.live('workspace.quantities.set', PART, 'set',
                 (Param('form', 'string', required=False, default='definition', choices=('definition', 'export'),
                        description='the inline form of the definition, or the Export this table form'),
                  Param('key', 'string', description='the option a control of the form sets'),
                  Param('value', 'any', description='its value (text, as the forms store it)'),
                  Param('with', 'object', required=False, nullable=True,
                        description='other options the same control writes with it (a rotating zone fills the '
                                    'axis, centre and speed; Over clears the zone; Snap picks a boundary)')),
                 result='{options: object}', errors=('not_found',),
                 description='A field of the selected definition\'s form: the form applies its rules (rows shown, '
                             'force region from the boundaries, a time Range ticks Over time) and the definition '
                             'is written.', **w),
        kit.live('workspace.quantities.include.set', PART, 'include', (Param('on', 'boolean'),),
                 result='{include: boolean}',
                 description='"Include in the case report" of the selected definition (written).', **w),
        kit.live('workspace.quantities.compute', PART, 'compute', long_running=True,
                 result='{computed: boolean, last_value: string, status: string}',
                 description='Compute: the selected definition is computed (refused while a form input is '
                             'flagged); the table, the Last value and the auto-save follow.', **w),
        kit.live('workspace.quantities.copy', PART, 'copy', result='{copied: boolean, status: string}',
                 description='Copy: the result table to the clipboard in the export settings.'),
        kit.live('workspace.quantities.export', PART, 'export',
                 (Param('path', 'string', kind='path_out', description='the file to write'),),
                 result='{path: string|null, status: string}',
                 description='Export…: the result table written to a file in the export settings.', **w),
        kit.live('workspace.quantities.rename', PART, 'rename', (Param('name', 'string'),),
                 result='{name: string|null, status: string}',
                 description='Rename…: the selected definition (the API\'s refusals show in the status line and '
                             'name is null).', **w),
        kit.live('workspace.quantities.unit.set', PART, 'unit',
                 (Param('unit', 'string', description='a unit the Units box lists, "" for SI'),),
                 result='{unit: string}',
                 description='Units: the result shown in another unit; saved with the definition.', **w),
        kit.live('workspace.quantities.show_in_scene', PART, 'showInScene', result='{shown: boolean, status: string}',
                 description='Show in scene: the value as an annotation of the displayed graphic, following '
                             'every Compute.'),
        kit.live('workspace.quantities.open_dialog', PART, 'openDialog', result='{opened: boolean}',
                 description='A double-click on a definition: its classic report dialog opens (the definition '
                             'is written first).', **w),
    ]


# --------------------------------------------------------------------------- FF-0469
# Step 4 S4 (2026-11-20): an unchanged save of a function-object report rewrites
# nothing either (as D-25 does for a report definition): the stored configuration
# is compared with the one the options give, and only a difference is written.
# Appended at the tail: the lines above are register-cited (FF-H712).
_definitionSaveAlwaysWritingFo = definition_save


def _definitionSaveUnchangedFo(kind: str, uuid: str, options: dict) -> dict:
    if kind != 'functionObject':
        return _definitionSaveAlwaysWritingFo(kind, uuid, options)
    from lxml import etree
    from foamflow.base.report.report import ReportManager
    _kind(kind)
    uid = _uid(uuid)
    options = dict(options or {})
    cfg = next((c for c in ReportManager.getFunctionObjectReports() if c.uuid == uid), None)
    if cfg is None:
        raise NotFound(f'no function-object report {uuid}', field='uuid')
    before = etree.tostring(cfg.toElement())
    write_fo(cfg, options)
    cfg.lastValue = str(options.get('lastValue') or '')
    if etree.tostring(cfg.toElement()) == before:
        return {'changed': False, 'uuid': str(uid)}           # nothing differs: no write
    _duplicate(lambda: ReportManager.updateFunctionObjectReport(cfg))
    return {'changed': True, 'uuid': str(uid)}


_definitionSaveUnchangedFo.__name__ = 'definition_save'
_definitionSaveUnchangedFo.__wrapped__ = _definitionSaveAlwaysWritingFo
definition_save = _definitionSaveUnchangedFo

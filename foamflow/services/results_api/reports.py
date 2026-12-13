# -*- coding: utf-8 -*-
"""``facade.results().reports`` -- REP-01..15 (API_CONTRACTS §5, owner REP).

One API over the two existing report stores (``ReportManager``: report
definitions ``/reports/definitions`` and function-object reports
``/reports/functionObjects``) and the one compute path (``_quantity`` planners
-> ``services.results.report_runner.runReports`` -> ``runStandalone``).

* Identity is the persisted uuid; a name is a label, unique across both stores
  (``report.py`` EOF override; a duplicate is ``ConflictError('duplicate_name')``).
* ``etag`` is the sha256 of the C14N of the record's ``toElement()``.
* Every T op runs the §2.2 guard (case current, workflow not busy), validates,
  then writes inside one ``_tx.transaction()``.
* ``compute`` (A) refuses while the solver runs (D-1) for every foamPostProcess
  kind (all but ``dpm``, which only reads cloud files) and returns a ``Job``.
* ``export`` (A) writes the user-chosen path through
  ``report_runner.writeTextFile`` (temp + ``os.replace``).
"""
from __future__ import annotations

import logging
import hashlib
import math
import uuid as _uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from . import _quantity as qc
from ._base import SubAPI
from ._jobs import start_job
from ._tx import transaction
from .errors import (AmbiguousTimeError, ConflictError, NotFoundError, ReferencedError,
                     RuntimeExecutionError, TimeUnavailableError, UnsupportedError, ValidationError)
from .types import (ExportReceipt, ObjectRef, OpReceipt, Reference, ValidationReport, _ApiValue,
                    check_etag, etag_of_element, store_text)

# --------------------------------------------------------------------- kinds and option schema
# (kind, computed_by)
KINDS = (('force', 'fo'), ('surface', 'fo'), ('volume', 'fo'), ('point', 'fo'), ('flux', 'fo'),
         ('functionObject', 'fo'), ('collateral', 'collateral'), ('dpm', 'dpm'))

# kind -> (inline form, Classic dialog)
GUI_OWNERS = {
    'force': ('quantity_forms.SPECS[force]', 'force_report_dialog.ForceReportDialog'),
    'surface': ('quantity_forms.SPECS[surface]', 'surface_report_dialog.SurfaceReportDialog'),
    'volume': ('quantity_forms.SPECS[volume]', 'volume_report_dialog.VolumeReportDialog'),
    'point': ('quantity_forms.SPECS[point]', 'point_report_dialog.PointReportDialog'),
    'flux': ('quantity_forms.SPECS[flux]', 'flux_report_dialog.FluxReportDialog'),
    'functionObject': ('quantity_forms.SPECS[functionObject]',
                       'function_object_report_dialog.FunctionObjectReportDialog'),
    'collateral': ('quantity_forms.SPECS[collateral]',
                   'collateral_fields_report_dialog.CollateralFieldsReportDialog'),
    'dpm': ('quantity_forms.SPECS[dpm]', 'dpm_summary_dialog.DpmSummaryDialog'),
}

# (name, type, enum source, unit, required_when, default)
# type: number | int | bool | text | enum | ids | token | tokens
FIELD_OPTIONS = (
    ('field', 'token', None, '', 'no fieldCodeName', ''),
    ('fieldCategory', 'text', None, '', '', ''),
    ('fieldCodeName', 'text', None, '', '', ''),
    ('fieldComponent', 'enum', 'components', '', '', ''),
)
KIND_OPTIONS = {
    'force': (
        ('boundaries', 'ids', 'boundaries', '', 'always', ''),
        ('specificationMethod', 'enum', 'directionMethods', '', '', 'direct'),
        ('dragX', 'number', None, '', '', '1'), ('dragY', 'number', None, '', '', '0'),
        ('dragZ', 'number', None, '', '', '0'),
        ('liftX', 'number', None, '', '', '0'), ('liftY', 'number', None, '', '', '1'),
        ('liftZ', 'number', None, '', '', '0'),
        ('AoA', 'number', None, 'deg', 'specificationMethod == AoA_AoS', '0'),
        ('AoS', 'number', None, 'deg', 'specificationMethod == AoA_AoS', '0'),
        ('pitchX', 'number', None, '', 'none or all three', ''),
        ('pitchY', 'number', None, '', 'none or all three', ''),
        ('pitchZ', 'number', None, '', 'none or all three', ''),
        ('centerX', 'number', None, 'm', '', '0'), ('centerY', 'number', None, 'm', '', '0'),
        ('centerZ', 'number', None, 'm', '', '0'),
        ('region', 'text', None, '', 'derived from boundaries (stored by the Classic dialog)', ''),
        # FF-0813: the Quantities page's torque rows (quantity_forms_p4._force)
        ('rotatingZone', 'text', None, '', 'an MRF zone of the case', ''),
        ('torqueAxisX', 'number', None, '', 'none or all three', ''),
        ('torqueAxisY', 'number', None, '', 'none or all three', ''),
        ('torqueAxisZ', 'number', None, '', 'none or all three', ''),
        ('rotationSpeed', 'number', None, 'rpm', '', ''),
    ),
    'surface': (
        ('surfaces', 'ids', 'surfaces', '', 'no surfaceKind/surfaceId', ''),
        ('surfaceKind', 'enum', 'surfaceKinds', '', '', ''),
        ('region', 'text', 'regions', '', 'a scaffold surface of a multi-region case', ''),
        ('surfaceId', 'text', None, '', 'surfaceKind given', ''),
        ('reportType', 'enum', 'surfaceReportTypes', '', '', 'areaWeightedAverage'),
        ('perSurface', 'bool', None, '', '', 'True'),
        ('combine', 'enum', 'combineModes', '', 'two or more surfaces', 'total'),      # FF-0813
    ),
    'volume': (
        ('volumeId', 'text', 'cellZones', '', 'over == zone', ''),
        ('over', 'enum', 'volumeOver', '', '', 'all'),
        ('selection', 'text', 'cellSelections', '', 'over == selection', ''),
        ('reportType', 'enum', 'volumeReportTypes', '', '', 'volumeAverage'),
    ),
    'point': (
        ('x', 'number', None, 'm', 'always', '0'), ('y', 'number', None, 'm', 'always', '0'),
        ('z', 'number', None, 'm', 'always', '0'),
        ('fields', 'tokens', None, '', 'no fieldCodeName', ''),
        ('snap', 'bool', None, '', '', 'False'),
        ('snapBoundary', 'text', 'boundaries', '', 'snap', ''),
    ),
    'flux': (
        ('field', 'text', None, '', '', 'phi'),
        ('includeNet', 'bool', None, '', '', 'True'),
        ('patches', 'ids', 'boundaries', '', '', ''),
        ('filter', 'text', None, '', '', ''),
        ('region', 'text', 'regions', '', '', ''),
    ),
    'functionObject': (
        ('key', 'enum', 'functionSpecs', '', 'always', ''),
        ('region', 'text', 'regions', '', '', ''),
        ('patches', 'ids', 'boundaries', '', 'the function object needs patches', ''),
        ('fields', 'tokens', None, '', 'the function object needs fields', 'p'),
        ('expressionRefs', 'ids', 'expressions', '', '', ''),
        ('dirX', 'number', None, '', '', '1'), ('dirY', 'number', None, '', '', '0'),
        ('dirZ', 'number', None, '', '', '0'),
        ('layerCount', 'int', None, '', '', '1'),
    ),
    'collateral': (
        ('fields', 'ids', 'collateralKeys', '', 'always', ''),
    ),
    'dpm': (
        ('cloudFilter', 'text', 'clouds', '', '', ''),
        ('latestOnly', 'bool', None, '', '', 'True'),
        ('filterField', 'enum', 'dpmFilters', '', '', 'd'),
        ('fmin', 'number', None, '', '', '0'),
        ('fmax', 'number', None, '', '', '1000'),
        ('includeEmpty', 'bool', None, '', '', 'False'),                             # FF-0813
    ),
}
# FF-0813: the Quantities page's time rows (quantity_forms_p4.timeRows) on these kinds
TIME_OPTIONS = (
    ('timeMode', 'enum', 'timeModes', '', '', 'latest'),
    ('timeValue', 'text', None, '', 'timeMode == time', ''),
    ('timeFrom', 'text', None, '', 'timeMode == range', ''),
    ('timeTo', 'text', None, '', 'timeMode == range', ''),
)
for _kind in ('surface', 'volume', 'force', 'point', 'flux'):
    KIND_OPTIONS[_kind] = KIND_OPTIONS[_kind] + TIME_OPTIONS
COMMON_OPTIONS = (
    ('exportFormat', 'enum', 'exportFormats', '', '', 'csv'),
    ('exportPrecision', 'int', None, '', '', '6'),
    ('exportHeader', 'bool', None, '', '', 'True'),
    ('exportUnits', 'bool', None, '', '', 'True'),
    ('overTime', 'bool', None, '', '', 'False'),
    ('includeInCaseReport', 'bool', None, '', '', 'False'),
    ('title', 'text', None, '', '', ''),
    ('lastValue', 'text', None, '', 'written by compute', ''),
    # FF-0813: the Quantities page's display unit and auto-save rows (quantities_page_p4, quantity_forms_p4)
    ('displayUnit', 'text', None, '', '', ''),
    ('autoSave', 'bool', None, '', '', 'False'),
    ('autoSavePath', 'text', None, '', 'autoSave', ''),
    ('autoSaveMode', 'enum', 'autoSaveModes', '', 'autoSave', 'overwrite'),
)
FIELD_KINDS = ('surface', 'volume', 'point')
POST_PROCESS_KINDS = ('force', 'surface', 'volume', 'point', 'flux', 'functionObject', 'collateral')
BOOL_TEXT = ('true', 'false', '1', '0', 'yes', 'no', 'on', 'off')
CASE_REPORT_SLOT = 'caseReport.rows'


@dataclass(frozen=True)
class OptionSpec(_ApiValue):
    name: str
    type: str
    enum: tuple = ()
    unit: str = ''
    required_when: str = ''
    default: str = ''


@dataclass(frozen=True)
class ReportKind(_ApiValue):
    kind: str
    computed_by: str
    options: tuple
    gui_owners: tuple


@dataclass(frozen=True)
class ReportRecord(_ApiValue):
    id: str
    name: str
    kind: str
    options: dict
    etag: str
    store: str                  # 'definition' | 'functionObject'


@dataclass(frozen=True)
class ReportPlan(_ApiValue):
    kind: str
    functions: dict
    fo_names: tuple
    expected_outputs: tuple     # postProcessing/[<region>/]<foName>/ directories, or written fields
    preview: str
    dimensions: dict            # field name -> Dimensions | None (header at the resolved region)
    units: dict                 # field name -> unit text
    resolution: object = None
    notes: tuple = ()


@dataclass(frozen=True)
class ReportResult(_ApiValue):
    kind: str
    id: Optional[str]
    headers: tuple
    units: tuple
    rows: tuple
    time: Optional[float]
    summary: str
    last_value: str
    prefix_rows: tuple
    series_headers: tuple
    series_units: tuple
    series: tuple
    notes: tuple
    preview: str
    resolution: object
    dimensions: dict
    command: str
    exit_code: Optional[int]
    files: tuple
    sha256: dict
    over_time: bool = False

    def table(self, over_time: bool = False):
        """(headers, units, rows) as the export form takes them (QuantityResult.exportTable)."""
        if over_time and self.series:
            return list(self.series_headers), list(self.series_units), [list(r) for r in self.series]
        return list(self.headers), list(self.units), [list(r) for r in self.prefix_rows + self.rows]


# --------------------------------------------------------------------- helpers
def _manager():
    from foamflow.base.report.report import ReportManager
    return ReportManager


def _enum_values(source: Optional[str]) -> tuple:
    """Enum members of a schema entry, resolved now (case-dependent ones read the CoreDB)."""
    if not source:
        return ()
    try:
        if source == 'components':
            return ('', 'MAGNITUDE', 'X', 'Y', 'Z')
        if source == 'directionMethods':
            return ('direct', 'AoA_AoS')
        if source == 'surfaceKinds':
            return ('boundary', 'scaffold')
        if source == 'volumeOver':
            return ('all', 'zone', 'selection')
        if source == 'exportFormats':
            return tuple(qc.EXPORT_EXT)
        if source == 'collateralKeys':
            return tuple(k for k, _t in qc.COLLATERAL_KEYS)
        if source == 'dpmFilters':
            return ('',) + tuple(k for k, _t in qc.DPM_FILTERS)
        if source == 'surfaceReportTypes':
            from foamflow.openfoam.function_objects.surface_field_value import SurfaceReportType
            return tuple(t.value for t in SurfaceReportType)
        if source == 'volumeReportTypes':
            from foamflow.openfoam.function_objects.vol_field_value import VolumeReportType
            return tuple(t.value for t in VolumeReportType)
        if source == 'functionSpecs':
            return tuple(k for k, _t in qc.functionSpecs())
        if source == 'timeModes':                     # FF-0813: quantity_forms_p4.TIME_MODES
            return ('latest', 'time', 'range')
        if source == 'combineModes':                  # FF-0813: quantity_forms_p4.COMBINE
            return ('total', 'difference')
        if source == 'autoSaveModes':                 # FF-0813: quantity_forms_p4.AUTO_SAVE_MODES
            return ('overwrite', 'append')
    except Exception:            # a case-dependent source with no case: no enum published
        return ()
    return ()


def _schema(kind: str) -> tuple:
    rows = KIND_OPTIONS[kind] + (FIELD_OPTIONS if kind in FIELD_KINDS else ()) + COMMON_OPTIONS
    return tuple(OptionSpec(n, t, _enum_values(e) if t == 'enum' else (), u, r, d) for n, t, e, u, r, d in rows)


def _schema_errors(kind: str, options: dict) -> tuple:
    """(errors, warnings) of the option values against the published schema."""
    errors, warnings = [], []
    specs = {s.name: s for s in _schema(kind)}
    for key, value in options.items():
        spec = specs.get(key)
        path = f'options.{key}'
        if spec is None:
            warnings.append({'path': path, 'code': 'unknown_option',
                             'message': f'{key} is not an option of a {kind} report (stored, not read)'})
            continue
        if value is None:
            continue
        text = '' if isinstance(value, bool) else str(value).strip()
        if spec.type == 'number' and text:
            try:
                v = float(text)
            except ValueError:
                errors.append({'path': path, 'code': 'not_a_number', 'message': f'{key} must be a number'})
                continue
            if not math.isfinite(v):
                errors.append({'path': path, 'code': 'non_finite', 'message': f'{key} must be finite'})
        elif spec.type == 'int' and text:
            try:
                v = float(text)
                if not v.is_integer():
                    raise ValueError
            except ValueError:
                errors.append({'path': path, 'code': 'not_an_integer',
                               'message': f'{key} must be a whole number'})
        elif spec.type == 'bool' and not isinstance(value, bool) and text.lower() not in BOOL_TEXT + ('',):
            errors.append({'path': path, 'code': 'not_a_bool', 'message': f'{key} must be true or false'})
        elif spec.type == 'enum' and spec.enum and text and text not in spec.enum:
            errors.append({'path': path, 'code': 'enum',
                           'message': f'{key} must be one of {", ".join(spec.enum)}; got {text!r}'})
        elif spec.type == 'ids' and kind == 'collateral' and key == 'fields':
            known = _enum_values('collateralKeys')
            bad = [w for w in qc.words(value) if w not in known]
            if bad:
                errors.append({'path': path, 'code': 'enum',
                               'message': f'unknown collateral field(s): {", ".join(bad)}'})
    return errors, warnings


def _reference_errors(kind: str, options: dict) -> list:
    """Boundary / surface ids that name nothing (guard step 4): refused here, before
    the planner would look them up (it raises a bare LookupError on a stale bcid)."""
    errors = []
    try:
        known = {str(b) for b, _label in qc.boundaryItems()}
    except Exception:
        return errors
    specs = {s[0]: s for s in KIND_OPTIONS.get(kind, ())}
    for key, spec in specs.items():
        if spec[2] != 'boundaries' or key not in options:
            continue
        missing = [w for w in qc.words(options.get(key)) if w not in known]
        if missing:
            errors.append({'path': f'options.{key}', 'code': 'not_found',
                           'message': f'no boundary with id {", ".join(missing)}'})
    if kind == 'surface':
        try:
            surfaces = {t for t, _label in qc.surfaceItems()}
        except Exception:
            surfaces = None
        if surfaces is not None:
            missing = [t for t in qc.surfaceTokens(options) if t not in surfaces]
            if missing:
                errors.append({'path': 'options.surfaces', 'code': 'not_found',
                               'message': f'no boundary or reportable scaffold {", ".join(missing)}'})
    return errors


# FieldRef.source -> the report categories it may name (types._REPORT_CATEGORY, plus geometry
# fields, which the solver writes too)
TOKEN_CATEGORIES = {'solver': ('basic', 'geometry'), 'collateral': ('collateral',), 'species': ('specie',),
                    'uds': ('userScalar',), 'phase': ('phase',)}
TOKEN_COMPONENTS = {'magnitude': 'MAGNITUDE', 'x': 'X', 'y': 'Y', 'z': 'Z'}


def report_token(ref) -> str:
    """The Quantities token (``<category>:<GUI codeName>:<COMP>``, ``_quantity.fieldToken``)
    of a ``FieldRef``.  ``FieldRef.to_report_token`` spells the FILE name
    (``basic:U:X``); the planners look fields up by GUI codeName
    (``basic:Velocity:X``), so the reports boundary maps the file name to the
    field the case offers (integrator ruling 2026-10-24)."""
    from foamflow.base.constants import FieldType
    from foamflow.openfoam.solver_field import SOLVER_FIELDS, getSolverFieldName
    if ref.source not in TOKEN_CATEGORIES:
        raise UnsupportedError(f'{ref.source} fields are not reported by the report kinds '
                               '(an expression field is reported through its function object)',
                               reason='kind', source=ref.source)
    matches = []
    for f in qc.availableFields():
        if getattr(f.category, 'value', '') not in TOKEN_CATEGORIES[ref.source]:
            continue
        names = {f.codeName}
        try:
            names.add(getSolverFieldName(f))
        except Exception:   # a field with no solver name keeps its codeName
            logging.getLogger(__name__).debug('no solver field name for %s', f, exc_info=True)
        if f in SOLVER_FIELDS:
            names.add(SOLVER_FIELDS[f])
        if ref.name in names:
            matches.append(f)
    if not matches:
        raise ValidationError(errors=[{'path': 'field', 'code': 'field_unavailable',
                                       'message': f'{ref.name!r} ({ref.source}) is not a field of this case'}])
    if len(matches) > 1:
        exact = [f for f in matches if f.codeName == ref.name]
        if len(exact) != 1:
            raise ValidationError(errors=[{'path': 'field', 'code': 'ambiguous_field',
                                           'message': f'{ref.name!r} names {len(matches)} fields: '
                                                      + ', '.join(f.codeName for f in matches)}])
        matches = exact
    f = matches[0]
    if f.type == FieldType.VECTOR:
        if ref.component is None:
            raise ValidationError(errors=[{'path': 'field.component', 'code': 'component_required',
                                           'message': f'{ref.name} is a vector: a report reads x, y, z or '
                                                      'magnitude'}])
        return qc.fieldToken(f, TOKEN_COMPONENTS[ref.component])
    if ref.component is not None:
        raise ValidationError(errors=[{'path': 'field.component', 'code': 'not_a_vector',
                                       'message': f'{ref.name} is a scalar; it has no component'}])
    return qc.fieldToken(f, '')


def _store_options(options: dict) -> dict:
    """Text values for the CoreDB ``propsToElement`` store (repr round-trip, §1.2);
    a ``FieldRef`` (or a list of them) becomes its Quantities token."""
    from .types import FieldRef
    out = {}
    for k, v in (options or {}).items():
        if v is None:
            continue
        if isinstance(v, FieldRef):
            v = report_token(v)
        elif isinstance(v, (list, tuple)) and v and all(isinstance(x, FieldRef) for x in v):
            v = [report_token(x) for x in v]
        if isinstance(v, bool):
            out[str(k)] = 'True' if v else 'False'          # the forms' and dialogs' spelling
        elif isinstance(v, (list, tuple)):
            out[str(k)] = ' '.join(str(x) for x in v)
        else:
            out[str(k)] = store_text(v)
    return out


def _typed(kind: str, options: dict) -> dict:
    """Store text -> typed values per the schema; unparseable text is left as text (never coerced)."""
    specs = {s.name: s for s in _schema(kind)} if kind in KIND_OPTIONS else {}
    out = {}
    for k, v in (options or {}).items():
        spec = specs.get(k)
        text = str(v).strip()
        try:
            if spec is None or text == '':
                out[k] = v
            elif spec.type == 'number':
                out[k] = float(text)
            elif spec.type == 'int':
                f = float(text)
                out[k] = int(f) if f.is_integer() else v
            elif spec.type == 'bool' and text.lower() in BOOL_TEXT:
                out[k] = qc.flag(text)
            elif spec.type in ('ids', 'tokens'):
                out[k] = tuple(qc.words(text))
            else:
                out[k] = v
        except ValueError:
            out[k] = v
    return out


def _fo_options(cfg) -> dict:
    """A function-object report as the Quantities planner's options (quantities_page._foOptions)."""
    try:
        direction = [str(v) for v in cfg.direction.toFloatList()]
    except Exception:
        direction = ['1', '0', '0']
    return {'key': cfg.functionObjectKey or '', 'region': cfg.region or '', 'patches': ' '.join(cfg.patches),
            'fields': ' '.join(cfg.fields), 'expressionRefs': ' '.join(cfg.expressionRefs),
            'dirX': direction[0], 'dirY': direction[1], 'dirZ': direction[2],
            'layerCount': str(cfg.layerCount)}


_FO_SPEC_KEYS = ('name', 'functionObjectKey', 'key', 'region', 'patches', 'fields', 'expressionRefs',
                 'direction', 'dirX', 'dirY', 'dirZ', 'layerCount')


def _fo_spec_to_options(spec: dict) -> dict:
    """A ``fo_report_create/set`` spec (FunctionObjectReportConfiguration fields) -> planner options."""
    o = {}
    for k, v in spec.items():
        if k == 'functionObjectKey':
            o['key'] = v
        elif k == 'direction':
            if isinstance(v, str):
                v = qc.words(v)
            try:
                x, y, z = (float(c) for c in v)
            except (TypeError, ValueError):
                raise ValidationError(errors=[{'path': 'direction', 'code': 'shape',
                                               'message': 'direction must be 3 numbers'}])
            o['dirX'], o['dirY'], o['dirZ'] = repr(x), repr(y), repr(z)
        elif k in ('patches', 'fields', 'expressionRefs') and isinstance(v, (list, tuple)):
            o[k] = ' '.join(str(x) for x in v)
        elif k != 'name':
            o[k] = v
    return _store_options(o)


def _write_fo(cfg, o: dict) -> None:
    """Planner options -> FunctionObjectReportConfiguration fields (quantities_page.ProjectStore._writeFo)."""
    from foamflow.base.xml_helper import Vector
    from foamflow_core.pfloat import PFloat
    cfg.functionObjectKey = o.get('key') or cfg.functionObjectKey
    cfg.region = o.get('region') or ''
    cfg.patches = qc.words(o.get('patches'))
    cfg.fields = qc.words(o.get('fields'))
    cfg.expressionRefs = qc.words(o.get('expressionRefs'))
    cfg.direction = Vector(*(PFloat(str(qc.number(o.get(k), d)))
                             for k, d in (('dirX', 1), ('dirY', 0), ('dirZ', 0))))
    cfg.layerCount = max(1, int(float(o.get('layerCount') or 1)))


def _record_of(obj) -> ReportRecord:
    from foamflow.base.report.report import FunctionObjectReportConfiguration
    if isinstance(obj, FunctionObjectReportConfiguration):
        return ReportRecord(str(obj.uuid), obj.name, 'functionObject', _typed('functionObject', _fo_options(obj)),
                            etag_of_element(obj.toElement()), 'functionObject')
    return ReportRecord(str(obj.uuid), obj.name, obj.kind, _typed(obj.kind, dict(obj.options or {})),
                        etag_of_element(obj.toElement()), 'definition')


def _find(report_id):
    """The stored object (ReportDefinition or FunctionObjectReportConfiguration) or NotFoundError."""
    key = str(report_id).strip()
    try:
        key = str(_uuid.UUID(key))
    except ValueError:
        raise NotFoundError(f'no report with id {report_id!r} (ids are uuids)', id=str(report_id))
    for obj in list(_manager().getReportDefinitions()) + list(_manager().getFunctionObjectReports()):
        if str(obj.uuid) == key:
            return obj
    raise NotFoundError(f'no report with id {report_id}', id=key)


def _options_of(obj) -> tuple:
    """(kind, planner options as stored text) of a stored object."""
    from foamflow.base.report.report import FunctionObjectReportConfiguration
    if isinstance(obj, FunctionObjectReportConfiguration):
        return 'functionObject', _fo_options(obj)
    return obj.kind, dict(obj.options or {})


def _check_name(name, exclude=None) -> str:
    from foamflow.base.report.report import isReportNameTaken
    text = str(name if name is not None else '').strip()
    if not text:
        raise ValidationError(errors=[{'path': 'name', 'code': 'required', 'message': 'a report name is required'}])
    if isReportNameTaken(text, exclude):
        raise ConflictError(f'A report named "{text}" already exists; choose another name.',
                            code='duplicate_name', name=text)
    return text


def _duplicate_guard(fn):
    """Run a store write; the store's DuplicateReportName becomes ConflictError('duplicate_name')."""
    from foamflow.base.report.report import DuplicateReportName
    try:
        return fn()
    except DuplicateReportName as exc:
        raise ConflictError(str(exc), code='duplicate_name')


def _fields_of(functions: dict) -> list:
    """(field, region) pairs the planned function objects read."""
    out = []
    for fo in functions.values():
        if not isinstance(fo, dict):
            continue
        region = str(fo.get('region') or '')
        names = fo.get('fields')
        names = list(names) if isinstance(names, (list, tuple)) else ([fo['field']] if fo.get('field') else [])
        for n in names:
            n = str(n)
            if n and (n, region) not in out:
                out.append((n, region))
    return out


def _expected_outputs(functions: dict, fo_names) -> tuple:
    out = []
    for name in fo_names:
        fo = functions.get(name) or {}
        region = str(fo.get('region') or '') if isinstance(fo, dict) else ''
        out.append(f'postProcessing/{region + "/" if region else ""}{name}/')
    return tuple(out)


def _refusal(exc) -> ValidationError:
    return ValidationError(errors=[{'path': 'options', 'code': 'refused', 'message': str(exc)}])


def _sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 16), b''):
            h.update(chunk)
    return h.hexdigest()


# --------------------------------------------------------------------- time resolution
def _resolve_time(ctx, time, region: str = ''):
    """(runner time argument, Resolution | None, over_time) for ``time`` (§1.4)."""
    from foamflow.services.results.results_context import AmbiguousTime, TimeUnavailable
    from foamflow.services.results.results_service import ResultsService
    if time == 'all':
        return None, None, True
    context = ResultsService.instance().context(ctx.case_root)
    try:
        if time in (None, 'latest'):
            latest = context.latest_value()
            if latest is None:
                raise TimeUnavailableError(f'no time is written in {ctx.case_root}', times=[])
            return 'latest', context.resolve(latest, region or None), False
        resolution = context.resolve(time, region or None)
    except TimeUnavailable as exc:
        raise TimeUnavailableError(str(exc), time=str(time), times=list(context.times()))
    except AmbiguousTime as exc:
        raise AmbiguousTimeError(str(exc), time=str(time))
    except ValueError as exc:
        raise ValidationError(errors=[{'path': 'time', 'code': 'time_syntax', 'message': str(exc)}])
    return resolution.dir_name, resolution, False


# --------------------------------------------------------------------- the sub-API
class ReportsAPI(SubAPI):
    """``results().reports`` (REP-01..15)."""

    NAME = 'reports'

    # REP-01 ---------------------------------------------------------------
    def kinds(self) -> tuple:
        """Every report kind with its computing path, option schema and GUI owners."""
        return tuple(ReportKind(kind, by, _schema(kind), GUI_OWNERS[kind]) for kind, by in KINDS)

    # REP-02 ---------------------------------------------------------------
    def list(self, kind: Optional[str] = None) -> tuple:
        """Both stores' records (definitions, then function-object reports), optionally of one kind."""
        self._require_case()
        if kind is not None and kind not in dict(KINDS):
            raise ValidationError(errors=[{'path': 'kind', 'code': 'enum', 'message': f'unknown report kind {kind!r}'}])
        records = [_record_of(o) for o in _manager().getReportDefinitions()]
        records += [_record_of(o) for o in _manager().getFunctionObjectReports()]
        return tuple(r for r in records if kind is None or r.kind == kind)

    # REP-03 ---------------------------------------------------------------
    def get(self, report_id) -> ReportRecord:
        self._require_case()
        return _record_of(_find(report_id))

    # REP-04 ---------------------------------------------------------------
    def validate(self, kind: str, options: dict, *, region: str = '') -> ValidationReport:
        """Schema check plus the planner's refusal (``QuantityRefusal``); nothing is written."""
        if kind not in dict(KINDS):
            return ValidationReport(False, ({'path': 'kind', 'code': 'enum',
                                             'message': f'unknown report kind {kind!r}'},))
        self._require_case()
        options = _store_options(options)
        errors, warnings = _schema_errors(kind, options)
        errors += _reference_errors(kind, options)
        if errors:
            return ValidationReport(False, tuple(errors), tuple(warnings))
        if region and kind in ('functionObject', 'flux') and not options.get('region'):
            options = dict(options, region=region)
        try:
            if kind == 'collateral':
                self._check_collateral(options)
            elif kind == 'dpm':
                self._check_dpm(options)
            elif kind == 'point' and not qc.meshLoaded():
                warnings.append({'path': 'options', 'code': 'region_unchecked',
                                 'message': 'no mesh is loaded: the point region is checked at compute'})
                if not qc.pointTokens(options):
                    errors.append({'path': 'options.fields', 'code': 'refused',
                                   'message': 'Select at least one field.'})
                for k in 'xyz':
                    if str(options.get(k, '')).strip() == '':
                        errors.append({'path': f'options.{k}', 'code': 'required',
                                       'message': 'Enter a finite number for each of X, Y and Z.'})
            else:
                planned = qc.plan(kind, options)
                if region:
                    for name, fo in planned.functions.items():
                        r = str(fo.get('region') or '') if isinstance(fo, dict) else ''
                        if r != region:
                            errors.append({'path': 'region', 'code': 'region_mismatch',
                                           'message': f'{name} runs in region {r or "default"!r}, '
                                                      f'not {region!r}'})
                            break
        except qc.QuantityRefusal as exc:
            errors.append({'path': 'options', 'code': 'refused', 'message': str(exc)})
        except ValidationError as exc:
            errors.extend(exc.errors)
        return ValidationReport(not errors, tuple(errors), tuple(warnings))

    @staticmethod
    def _check_collateral(options: dict) -> None:
        keys = qc.words(options.get('fields'))
        if not keys:
            raise qc.QuantityRefusal('Select Fields.')
        off = qc.collateralAvailability()
        refused = [k for k in keys if k in off]
        if refused:
            raise ValidationError(errors=[{'path': 'options.fields', 'code': 'unavailable',
                                           'message': f'{k}: {off[k]}'} for k in refused])

    @staticmethod
    def _check_dpm(options: dict) -> None:
        clouds = qc.clouds()
        if not clouds:
            raise qc.QuantityRefusal('No particle cloud was written in this case.')
        wanted = str(options.get('cloudFilter') or '').strip()
        if wanted and not any(c == wanted or wanted in c for c in clouds):
            raise qc.QuantityRefusal(f'No cloud matches {wanted!r} (clouds: {", ".join(clouds)}).')

    # REP-05 ---------------------------------------------------------------
    def plan(self, kind: str, options: dict, *, region: str = '', time='latest') -> ReportPlan:
        """The v13 function-object dictionary the compute would run; nothing is written or run."""
        ctx = self._require_case()
        report = self.validate(kind, options, region=region)
        if not report.ok:
            raise ValidationError(errors=report.errors)
        options = _store_options(options)
        if region and kind in ('functionObject', 'flux') and not options.get('region'):
            options = dict(options, region=region)
        _arg, resolution, _over = _resolve_time(ctx, time, region) if kind != 'dpm' else (None, None, False)
        notes = tuple(w['message'] for w in report.warnings)
        if kind == 'collateral':
            from foamflow.core_utils.collateral_fields import collateralFieldDict
            fields = qc.collateralFields(qc.words(options.get('fields')))
            functions = collateralFieldDict(list(fields))
            names = tuple(functions)
            return ReportPlan(kind, functions, names, tuple(f'<time>/{f.codeName}' for f in fields),
                              qc.previewText(functions), {}, {}, resolution, notes)
        if kind == 'dpm':
            clouds = tuple(c for c in qc.clouds() if not options.get('cloudFilter')
                           or options['cloudFilter'] in c)
            return ReportPlan(kind, {}, (), tuple(f'lagrangian/{c}' for c in clouds), '', {}, {}, None,
                              notes + (f'reads clouds {", ".join(clouds)}',))
        try:
            planned = qc.plan(kind, options)
        except qc.QuantityRefusal as exc:
            raise _refusal(exc)
        dims, units = {}, {}
        for name, r in _fields_of(planned.functions):
            dims[name] = qc.fieldDimensions(name, r)
            units[name] = qc.unitText(dims[name]) if dims[name] is not None else ''
        return ReportPlan(kind, dict(planned.functions), tuple(planned.foNames),
                          _expected_outputs(planned.functions, planned.foNames),
                          planned.preview or qc.previewText(planned.functions), dims, units, resolution, notes)

    # REP-06 ---------------------------------------------------------------
    def create(self, kind: str, options: dict, *, name: Optional[str] = None) -> ReportRecord:
        """A new saved definition (validated first); ``functionObject`` goes to the FO store."""
        self._guard_mutation('REP-06')
        report = self.validate(kind, options)
        if not report.ok:
            raise ValidationError(errors=report.errors)
        from foamflow.base.report.report import FunctionObjectReportConfiguration, ReportDefinition
        stored = _store_options(options)
        if kind == 'functionObject':
            text = _check_name(name if name is not None else _manager().newName())
            cfg = FunctionObjectReportConfiguration.new(stored.get('key'))
            cfg.name = text
            _write_fo(cfg, stored)
            with transaction():
                _duplicate_guard(lambda: _manager().addFunctionObjectReport(cfg))
            return self.get(cfg.uuid)
        text = _check_name(name if name is not None else _manager().newDefinitionName(kind))
        definition = ReportDefinition.new(text, kind, stored)
        with transaction():
            _duplicate_guard(lambda: _manager().addReportDefinition(definition))
        return self.get(definition.uuid)

    # REP-07 ---------------------------------------------------------------
    def set(self, report_id, options_patch: dict, *, if_match: Optional[str] = None) -> ReportRecord:
        """Merge ``options_patch`` (a None value removes the key) and revalidate the whole definition."""
        self._guard_mutation('REP-07')
        obj = _find(report_id)
        check_etag(_record_of(obj).etag, if_match)
        kind, current = _options_of(obj)
        merged = dict(current)
        for k, v in (options_patch or {}).items():
            if v is None:
                merged.pop(k, None)
            else:
                merged[k] = v
        merged = _store_options(merged)
        report = self.validate(kind, merged)
        if not report.ok:
            raise ValidationError(errors=report.errors)
        if kind == 'functionObject' and _record_of(obj).store == 'functionObject':
            _write_fo(obj, merged)
            with transaction():
                _duplicate_guard(lambda: _manager().updateFunctionObjectReport(obj))
            return self.get(obj.uuid)
        if merged == {k: str(v) for k, v in (obj.options or {}).items()}:
            return _record_of(obj)                 # D-25: an unchanged save rewrites nothing
        obj.options = merged
        with transaction():
            _duplicate_guard(lambda: _manager().updateReportDefinition(obj))
        return self.get(obj.uuid)

    # REP-08 ---------------------------------------------------------------
    def rename(self, report_id, name: str, *, if_match: Optional[str] = None) -> ReportRecord:
        self._guard_mutation('REP-08')
        obj = _find(report_id)
        check_etag(_record_of(obj).etag, if_match)
        text = _check_name(name, obj.uuid)
        if text == obj.name:
            return _record_of(obj)
        obj.name = text
        with transaction():
            if _record_of(obj).store == 'functionObject':
                _duplicate_guard(lambda: _manager().updateFunctionObjectReport(obj))
            else:
                _duplicate_guard(lambda: _manager().updateReportDefinition(obj))
        return self.get(obj.uuid)

    # REP-09 ---------------------------------------------------------------
    def duplicate(self, report_id, *, name: Optional[str] = None) -> ReportRecord:
        """A copy under a new uuid; scaffold/expression references are copied (they are references)."""
        import copy
        from foamflow.base.report.report import FunctionObjectReportConfiguration, ReportDefinition
        self._guard_mutation('REP-09')
        obj = _find(report_id)
        if isinstance(obj, FunctionObjectReportConfiguration):
            text = _check_name(name if name is not None else _manager().newName())
            dup = FunctionObjectReportConfiguration.new(obj.functionObjectKey)
            dup.name = text
            dup.region = obj.region
            dup.patches = list(obj.patches)
            dup.fields = list(obj.fields)
            dup.expressionRefs = list(obj.expressionRefs)
            dup.direction = copy.copy(obj.direction)
            dup.layerCount = obj.layerCount
            with transaction():
                _duplicate_guard(lambda: _manager().addFunctionObjectReport(dup))
            return self.get(dup.uuid)
        text = _check_name(name if name is not None else _manager().newDefinitionName(obj.kind))
        dup = ReportDefinition.new(text, obj.kind, dict(obj.options or {}))
        with transaction():
            _duplicate_guard(lambda: _manager().addReportDefinition(dup))
        return self.get(dup.uuid)

    # REP-10 ---------------------------------------------------------------
    def remove(self, report_id, *, policy: str = 'refuse', if_match: Optional[str] = None) -> OpReceipt:
        """Refuses while a consumer refers to the report; ``detach`` drops the case-report row with it."""
        ctx = self._guard_mutation('REP-10')
        if policy not in ('refuse', 'detach'):
            raise ValidationError(errors=[{'path': 'policy', 'code': 'enum',
                                           'message': "policy must be 'refuse' or 'detach'"}])
        obj = _find(report_id)
        record = _record_of(obj)
        check_etag(record.etag, if_match)
        refs = self.references(obj.uuid)
        if refs and policy == 'refuse':
            raise ReferencedError(f'{record.name} is used by ' + ', '.join(r.name for r in refs),
                                  references=refs)
        with transaction():
            if record.store == 'functionObject':
                _manager().removeFunctionObjectReport(obj.uuid)
            else:
                _manager().removeReportDefinition(obj.uuid)
        return OpReceipt('REP-10', ObjectRef('report', record.id), record.etag, None,
                         ctx.current_generation(), True)

    # REP-11 ---------------------------------------------------------------
    def compute(self, id_or_spec, *, time='latest', region: str = ''):
        """Run the report (``Job[ReportResult]``).  ``id_or_spec`` is a saved report id or
        ``{'kind': ..., 'options': {...}}``.  ``time``: 'latest', 'all' (series) or one written time."""
        ctx = self._require_case()
        if isinstance(id_or_spec, dict):
            kind = id_or_spec.get('kind')
            options = _store_options(id_or_spec.get('options') or {})
            rid = None
        else:
            obj = _find(id_or_spec)
            kind, options = _options_of(obj)
            rid = str(obj.uuid)
        if kind not in dict(KINDS):
            raise ValidationError(errors=[{'path': 'kind', 'code': 'enum', 'message': f'unknown report kind {kind!r}'}])
        self._guard_job('REP-11', post_process=kind in POST_PROCESS_KINDS)
        if region and kind in ('functionObject', 'flux') and not options.get('region'):
            options = dict(options, region=region)
        report = self.validate(kind, options, region=region)
        if not report.ok:
            raise ValidationError(errors=report.errors)
        if kind in ('collateral', 'dpm'):
            if time not in ('latest', None) and not (kind == 'dpm' and time == 'all'):
                raise UnsupportedError(f'{kind} reports compute at the latest time only'
                                       + (' or over all times' if kind == 'dpm' else ''),
                                       reason='not_offered', time=str(time))
            arg, resolution, over = (None, None, time == 'all')
            if kind == 'collateral':
                arg, resolution, over = _resolve_time(ctx, 'latest', region)
            if kind == 'dpm':
                options = dict(options, latestOnly='False' if over else 'True')
            planned = None
        else:
            arg, resolution, over = _resolve_time(ctx, time, region)
            try:
                planned = qc.plan(kind, options)
            except qc.QuantityRefusal as exc:
                raise _refusal(exc)
        key = ('report', rid or hashlib.sha256(repr((kind, sorted(options.items()))).encode()).hexdigest())
        times = None if over or resolution is None else [resolution.value]
        if kind == 'collateral':
            # A collateral report WRITES fields and reads none back: its own
            # fields_written (TIMES <latest>) must not deliver it as stale (A4).
            times = []

        async def produce(job):
            return await _produce(job, kind, rid, options, planned, arg, resolution, over)
        return start_job('REP-11', ctx, produce, times=times, key=key)

    # REP-12 ---------------------------------------------------------------
    def export(self, result: ReportResult, path, *, fmt: str = 'csv', precision: int = 6, header: bool = True,
               over_time: bool = False):
        """Write the result table to ``path`` (the caller chose it; not owned) -> ``Job[ExportReceipt]``."""
        ctx = self._guard_job('REP-12', post_process=False)
        if isinstance(result, dict):
            result = _result_from_json(result)   # FF-0280: the result by value (its JSON form)
        errors = []
        if not isinstance(result, ReportResult):
            errors.append({'path': 'result', 'code': 'type', 'message': 'result must be a ReportResult'})
        if fmt not in qc.EXPORT_EXT:
            errors.append({'path': 'fmt', 'code': 'enum',
                           'message': f'fmt must be one of {", ".join(qc.EXPORT_EXT)}'})
        if isinstance(precision, bool) or not isinstance(precision, int) or not 0 <= precision <= 17:
            errors.append({'path': 'precision', 'code': 'range', 'message': 'precision must be 0..17'})
        target = Path(path)
        if not target.parent.is_dir():
            errors.append({'path': 'path', 'code': 'no_directory',
                           'message': f'{target.parent} is not an existing directory'})
        if over_time and isinstance(result, ReportResult) and not result.series:
            errors.append({'path': 'over_time', 'code': 'no_series',
                           'message': 'the result has no series (compute with time="all")'})
        if errors:
            raise ValidationError(errors=errors)
        headers, units, rows = result.table(over_time)
        text = qc.exportText(headers, units, rows, fmt_=fmt, precision=precision, header=header)

        async def produce(job):
            from foamflow.services.results.report_runner import writeTextFile
            payload = writeTextFile(target, text)
            return ExportReceipt(target, hashlib.sha256(payload).hexdigest(), len(rows), tuple(headers))
        return start_job('REP-12', ctx, produce, key=('report-export', str(target.resolve())))

    # REP-13 ---------------------------------------------------------------
    def fo_report_create(self, spec: dict) -> ReportRecord:
        """A function-object report from FunctionObjectReportConfiguration fields
        (``functionObjectKey``, ``name``, ``region``, ``patches``, ``fields``,
        ``expressionRefs``, ``direction``, ``layerCount``)."""
        self._guard_mutation('REP-13')
        spec = dict(spec or {})
        unknown = sorted(k for k in spec if k not in _FO_SPEC_KEYS)
        if unknown:
            raise ValidationError(errors=[{'path': k, 'code': 'unknown_option',
                                           'message': f'{k} is not a function-object report field'} for k in unknown])
        options = _fo_spec_to_options(spec)
        report = self.validate('functionObject', options)
        if not report.ok:
            raise ValidationError(errors=report.errors)
        from foamflow.base.report.report import FunctionObjectReportConfiguration
        text = _check_name(spec['name'] if spec.get('name') is not None else _manager().newName())
        cfg = FunctionObjectReportConfiguration.new(options['key'])
        cfg.name = text
        _write_fo(cfg, options)
        with transaction():
            _duplicate_guard(lambda: _manager().addFunctionObjectReport(cfg))
        return self.get(cfg.uuid)

    # REP-14 ---------------------------------------------------------------
    def fo_report_set(self, report_id, patch: dict, *, if_match: Optional[str] = None) -> ReportRecord:
        from foamflow.base.report.report import FunctionObjectReportConfiguration
        self._guard_mutation('REP-14')
        obj = _find(report_id)
        if not isinstance(obj, FunctionObjectReportConfiguration):
            raise UnsupportedError(f'{obj.name} is a {obj.kind} definition, not a function-object report; '
                                   'use set()', reason='kind', id=str(obj.uuid))
        check_etag(_record_of(obj).etag, if_match)
        patch = dict(patch or {})
        unknown = sorted(k for k in patch if k not in _FO_SPEC_KEYS)
        if unknown:
            raise ValidationError(errors=[{'path': k, 'code': 'unknown_option',
                                           'message': f'{k} is not a function-object report field'} for k in unknown])
        options = dict(_fo_options(obj))
        options.update(_fo_spec_to_options({k: v for k, v in patch.items() if k != 'name'}))
        report = self.validate('functionObject', options)
        if not report.ok:
            raise ValidationError(errors=report.errors)
        if 'name' in patch:
            obj.name = _check_name(patch['name'], obj.uuid)
        _write_fo(obj, options)
        with transaction():
            _duplicate_guard(lambda: _manager().updateFunctionObjectReport(obj))
        return self.get(obj.uuid)

    # REP-15 ---------------------------------------------------------------
    def references(self, report_id) -> tuple:
        """Consumers of the report: the case report's Results summary (``includeInCaseReport``)."""
        self._require_case()
        obj = _find(report_id)
        _kind, options = _options_of(obj)
        refs = []
        if qc.flag(options.get('includeInCaseReport'), False):
            refs.append(Reference('caseReport', 'case-report', 'Case report', CASE_REPORT_SLOT))
        return tuple(refs)


async def _produce(job, kind, rid, options, planned, arg, resolution, over) -> ReportResult:
    """The job body of REP-11."""
    from foamflow.services.results import report_runner
    receipt = {}
    try:
        if kind == 'collateral':
            res = await qc.computeCollateral(options)
        elif kind == 'dpm':
            res = await qc.computeDpm(options)
        elif getattr(planned, 'computeInPython', None) is not None:
            res = await planned.computeInPython(arg, over)      # CS C: a Volume report over a cell selection
        else:
            outputs = await report_runner.runReports(planned.functions, planned.foNames, time=arg,
                                                     receipt=receipt, onProcess=job.on_cancel)
            res = planned.extract(outputs, over)
            res.preview = planned.preview
    except qc.QuantityRefusal as exc:
        raise _refusal(exc)
    except report_runner.ReportError as exc:
        raise RuntimeExecutionError(str(exc), exit_code=receipt.get('exit_code'),
                                    log_tail=receipt.get('log_tail', ''), command=receipt.get('command', ''))
    dims = {}
    if planned is not None:
        for name, r in _fields_of(planned.functions):
            dims[name] = qc.fieldDimensions(name, r)
    files = tuple(receipt.get('files', ()))
    return ReportResult(
        kind=kind, id=rid, headers=tuple(res.headers), units=tuple(res.units),
        rows=tuple(tuple(r) for r in res.rows), time=res.time, summary=res.summary, last_value=res.lastValue,
        prefix_rows=tuple(tuple(r) for r in res.prefixRows), series_headers=tuple(res.seriesHeaders),
        series_units=tuple(res.seriesUnits), series=tuple(tuple(r) for r in res.series),
        notes=tuple(res.notes) + ((job.note,) if job.note else ()), preview=res.preview,
        resolution=resolution, dimensions=dims, command=receipt.get('command', ''),
        exit_code=receipt.get('exit_code'), files=files, sha256=dict(receipt.get('sha256', {})),
        over_time=over)



def solver_running_refusal(op_id: str = '') -> Optional[str]:
    """D-1 for the Classic dialogs and the inline Quantities form: the refusal
    text when a solver runs on the open case (``_base.refuse_if_solver_running``,
    the rule ``compute`` applies), else None.  With no case bound any running
    solver refuses (the helper's own rule for ``ctx=None``)."""
    from . import _base
    from .errors import BusyError
    from .types import ApiContext
    try:
        ctx = ApiContext.bind()
    except Exception:            # no case open / no results service: the ctx=None rule
        ctx = None
    try:
        _base.refuse_if_solver_running(ctx, op_id)
    except BusyError as exc:
        return str(exc)
    return None


SUBAPI = ReportsAPI


# W4 REP (S-OVR): a report job's own field writes do not make it stale.  The
# run's announcements are held (report_runner._w4HeldAnnouncements) and made
# on the next loop turn -- after Job._run has judged staleness, which follows
# the factory's return with no await in between.  Collateral keeps its
# times=[] rule (computeCollateral announces directly).
_produceAnnouncingAtOnce = _produce


async def _produce(job, kind, rid, options, planned, arg, resolution, over) -> ReportResult:
    import asyncio
    from foamflow.services.results import report_runner
    if planned is None:
        return await _produceAnnouncingAtOnce(job, kind, rid, options, planned, arg, resolution, over)
    held = []
    token = report_runner._w4HeldAnnouncements.set(held)
    try:
        return await _produceAnnouncingAtOnce(job, kind, rid, options, planned, arg, resolution, over)
    finally:
        report_runner._w4HeldAnnouncements.reset(token)
        if held:
            asyncio.get_running_loop().call_soon(report_runner.announceHeld, list(held))

# W4 REP D-1: a FieldRef names a FILE.  On a p_rgh module 'p' is SOLVER_FIELDS
# [PRESSURE] and also STATIC_PRESSURE's file; the field whose solver file is
# exactly ref.name wins, so 'p' is static pressure and 'p_rgh' the solved one.
_reportTokenAnyName = report_token


def report_token(ref) -> str:  # noqa: F811
    import dataclasses
    from foamflow.openfoam.solver_field import getSolverFieldName
    if ref.source in TOKEN_CATEGORIES:
        exact = []
        for f in qc.availableFields():
            if getattr(f.category, 'value', '') not in TOKEN_CATEGORIES[ref.source]:
                continue
            try:
                if getSolverFieldName(f) == ref.name:
                    exact.append(f)
            except Exception:   # a field with no solver name: the codeName rules apply
                logging.getLogger(__name__).debug('no solver field name for %s', f, exc_info=True)
        if len(exact) == 1 and exact[0].codeName != ref.name:
            ref = dataclasses.replace(ref, name=exact[0].codeName)
    return _reportTokenAnyName(ref)

# W4 REP D-2: a field the run cannot read is a typed, field-naming refusal.
_refusalAnyReason = _refusal


def _refusal(exc) -> ValidationError:  # noqa: F811
    fields = getattr(exc, 'fields', None)
    if fields:
        return ValidationError(errors=[{'path': 'options.fields', 'code': 'field_unavailable',
                                        'message': str(exc), 'fields': list(fields)}])
    return _refusalAnyReason(exc)


_validateAnyReason = ReportsAPI.validate


def _validateTypingFieldRefusals(self, kind, options, *, region=''):
    """A 'refused' entry raised by a field the run cannot read becomes code
    'field_unavailable' with the refused names (same message)."""
    import dataclasses
    token = qc.lastFieldRefusal.set(None)
    try:
        report = _validateAnyReason(self, kind, options, region=region)
        exc = qc.lastFieldRefusal.get()
    finally:
        qc.lastFieldRefusal.reset(token)
    if exc is None or report.ok:
        return report
    errors = tuple(dict(_refusal(exc).errors[0]) if e.get('code') == 'refused' and e.get('message') == str(exc)
                   else e for e in report.errors)
    return dataclasses.replace(report, errors=errors)


ReportsAPI.validate = _validateTypingFieldRefusals


# ---------------------------------------------------------------------------
# W4 REP Phase F (S-OVR / S-APPEND): REP's side of the reference integration.
#
# (1) expressionRefs naming no expression are refused by validate (code
#     'not_found'), so create / set / fo_report_create / fo_report_set / compute
#     refuse them before the planner (which refuses them too:
#     _quantity.ExpressionRefRefusal).  The closure itself is EXP-13's
#     (_quantity.expressionFunctions).
# (2) The reference slots REP holds, for the SCF and EXP registries
#     (PACKAGE_INTERFACES §3, register_reference_slot / detach_slot):
#       report.options.<key>   -- 'scaffold:<uuid>' tokens (surfaces, surfaceId)
#       report.expressionRefs  -- expression uuids of a function-object report
#     ``scaffold_slot_references`` / ``expression_slot_references`` list them,
#     ``detach_scaffold_slot`` / ``detach_expression_slot`` remove them from
#     every report in the caller's transaction.  ``register_reference_slots``
#     hands them to the host modules once SCF / MON-EXPR provide them.
_referenceErrorsNoExpressions = _reference_errors


def _reference_errors(kind: str, options: dict) -> list:  # noqa: F811
    errors = _referenceErrorsNoExpressions(kind, options)
    if kind == 'functionObject':
        try:
            missing = qc.missingExpressionRefs(options.get('expressionRefs'))
        except Exception:
            missing = []
        if missing:
            errors.append({'path': 'options.expressionRefs', 'code': 'not_found',
                           'message': f'no expression with id {", ".join(missing)}'})
    return errors


EXPRESSION_REFS_SLOT = 'report.expressionRefs'


def _scaffoldKeys(options: dict, scaffold_id: str) -> list:
    """Option keys of a report definition that hold scaffold ``scaffold_id``."""
    token = f'scaffold:{scaffold_id}'
    keys = []
    for key, value in (options or {}).items():
        ws = qc.words(value)
        if token in ws or (key == 'surfaceId' and scaffold_id in ws
                           and str((options or {}).get('surfaceKind', '')) == 'scaffold'):
            keys.append(key)
    return keys


def scaffold_slot_references(scaffold_id) -> list:
    """Reference('report', <id>, <name>, 'report.options.<key>') for every report
    definition holding scaffold ``scaffold_id`` (every token, not only the first)."""
    sid = str(scaffold_id)
    out = []
    for r in _manager().getReportDefinitions():
        for key in _scaffoldKeys(r.options, sid):
            out.append(Reference('report', str(r.uuid), r.name, f'report.options.{key}'))
    return out


def expression_slot_references(expression_id) -> list:
    """Reference('report', <id>, <name>, 'report.expressionRefs') for every
    report that references expression ``expression_id`` -- function-object reports
    AND saved definitions carrying ``expressionRefs`` (AH RF P2-01)."""
    from ._expression_refs import report_consumers
    return report_consumers(expression_id)


def detach_scaffold_slot(scaffold_id) -> list:
    """Remove scaffold ``scaffold_id`` from every report definition (in the
    caller's transaction); the references that were removed."""
    sid = str(scaffold_id)
    token = f'scaffold:{sid}'
    removed = []
    for r in _manager().getReportDefinitions():
        keys = _scaffoldKeys(r.options, sid)
        if not keys:
            continue
        options = dict(r.options or {})
        for key in keys:
            removed.append(Reference('report', str(r.uuid), r.name, f'report.options.{key}'))
            if key == 'surfaceId':
                options['surfaceId'], options['surfaceKind'] = '', ''
            else:
                options[key] = ' '.join(w for w in qc.words(options[key]) if w != token)
        r.options = options
        _manager().updateReportDefinition(r)
    return removed


def detach_expression_slot(expression_id) -> list:
    """Remove expression ``expression_id`` -- its id and its output field -- from
    every report in both stores (in the caller's transaction); the references removed."""
    from ._expression_refs import detach_all_reports
    return detach_all_reports(expression_id)


REFERENCE_SLOTS = {
    'scaffolds': (scaffold_slot_references, detach_scaffold_slot),
    'expressions': (expression_slot_references, detach_expression_slot),
}


def register_reference_slots() -> list:
    """Register REP's slots with each host sub-API module that offers
    ``register_reference_slot`` (SCF, MON-EXPR); the hosts registered with.
    Run once, at import; a host that is not there yet is skipped (the host's
    registry keys slots by owner kind, so a repeat call replaces, never adds)."""
    import importlib
    import importlib.util
    import logging
    from . import _ops
    done = []
    for host, (refs, detach) in REFERENCE_SLOTS.items():
        module = _ops.OP_TABLE[_ops.RESULTS][host]['module']
        try:
            if importlib.util.find_spec(module) is None:
                continue
            register = getattr(importlib.import_module(module), 'register_reference_slot', None)
        except Exception:
            logging.getLogger(__name__).warning('reference slots: %s not importable', module, exc_info=True)
            continue
        if not callable(register):
            continue
        try:
            register('report', refs, detach=detach)
        except TypeError:           # a host without per-slot detach: references only
            register('report', refs)
        done.append(host)
    return done


try:
    register_reference_slots()
except Exception:  # a host's import cycle must not break the reports API
    import logging as _w4logging
    _w4logging.getLogger(__name__).warning('reference slots not registered', exc_info=True)


# W4 REP Phase F: when _jobs excludes a job's own invalidation emits from its
# staleness (proposal in register_proposals: ``_jobs.EXCLUDES_OWN_EMITS``), the
# REP-side hold above is no longer needed and is skipped.
_produceHoldingAnnouncements = _produce


async def _produce(job, kind, rid, options, planned, arg, resolution, over) -> ReportResult:  # noqa: F811
    from . import _jobs
    if getattr(_jobs, 'EXCLUDES_OWN_EMITS', False):
        return await _produceAnnouncingAtOnce(job, kind, rid, options, planned, arg, resolution, over)
    return await _produceHoldingAnnouncements(job, kind, rid, options, planned, arg, resolution, over)


# ---------------------------------------------------------------------------
# P3 REP-15: a report name is also the export file stem, so a name that is a
# path ("../x"), holds path or wildcard characters, or runs to 150 characters
# is refused (code 'invalid_name').  Letters (any script), digits, spaces and
# _ - . ( ) + are allowed, up to REPORT_NAME_MAX characters, starting with a
# letter, digit or "_".  Names already stored are not touched; a new name is checked.
import re as _p3_re  # noqa: E402

REPORT_NAME_MAX = 64
_REPORT_NAME_RE = _p3_re.compile(r'^\w[\w .()+-]*$')


def name_refusal(name) -> str:
    """Why ``name`` cannot be a report name ('' when it can; emptiness is the caller's check)."""
    text = str(name if name is not None else '').strip()
    if not text:
        return ''
    if len(text) > REPORT_NAME_MAX:
        return f'A report name has at most {REPORT_NAME_MAX} characters ({len(text)} given).'
    if '..' in text or not _REPORT_NAME_RE.match(text):
        return ('A report name uses letters, digits, spaces and _ - . ( ) + only, starts with a letter, '
                'digit or _ and holds no "..", because it also names the exported file.')
    return ''


_check_name_any_characters = _check_name


def _check_name(name, exclude=None) -> str:  # noqa: F811
    message = name_refusal(name)
    if message:
        raise ValidationError(errors=[{'path': 'name', 'code': 'invalid_name', 'message': message}])
    return _check_name_any_characters(name, exclude)


# ---------------------------------------------------------------------------
# AH RF P2-02: the region guard read only the separately supplied ``region``
# argument, so a report whose STORED option names one region and whose
# expressionRefs name an expression of another passed save (create, set,
# fo_report_*), plan and compute.  The effective region (argument, else the
# stored option) is resolved once and every dependency -- each referenced
# expression and each planned producer -- must be in it (code 'region_mismatch').
_validateArgumentRegionOnly = ReportsAPI.validate


def _validateEveryDependencyRegion(self, kind, options, *, region=''):
    import dataclasses
    report = _validateArgumentRegionOnly(self, kind, options, region=region)
    if not report.ok:
        return report
    from ._report_regions import report_region_errors
    errors = report_region_errors(kind, _store_options(options), region)
    if not errors:
        return report
    return dataclasses.replace(report, ok=False, errors=tuple(report.errors) + tuple(errors))


ReportsAPI.validate = _validateEveryDependencyRegion


# --------------------------------------------------------------------------- FF-0280
_RESULT_TUPLES = ('headers', 'units', 'rows', 'prefix_rows', 'series_headers', 'series_units', 'series',
                  'notes', 'files')


def _result_from_json(data: dict) -> 'ReportResult':
    """A ReportResult from its JSON form (what reports.compute's job answers through the
    API), so reports.export is callable by value. The table fields (kind, id, headers,
    units, rows, time, summary, last_value) are required; the others default to empty.
    A wrong shape is a ValidationError."""
    import dataclasses
    required = ('kind', 'id', 'headers', 'units', 'rows', 'time', 'summary', 'last_value')
    missing = [k for k in required if k not in data]
    if missing:
        raise ValidationError(errors=[{'path': 'result', 'code': 'missing',
                                       'message': f'result lacks {", ".join(missing)}'}])
    names = {f.name for f in dataclasses.fields(ReportResult)}
    values = {'prefix_rows': (), 'series_headers': (), 'series_units': (), 'series': (), 'notes': (),
              'preview': '', 'resolution': None, 'dimensions': {}, 'command': '', 'exit_code': None,
              'files': (), 'sha256': {}}
    values.update({k: v for k, v in data.items() if k in names})
    for k in _RESULT_TUPLES:
        v = values.get(k)
        if v is None:
            v = ()
        if not isinstance(v, (list, tuple)):
            raise ValidationError(errors=[{'path': f'result.{k}', 'code': 'type',
                                           'message': f'result.{k} must be a list'}])
        values[k] = tuple(tuple(r) if isinstance(r, (list, tuple)) else r for r in v)
    for k in ('dimensions', 'sha256'):
        if not isinstance(values.get(k) or {}, dict):
            raise ValidationError(errors=[{'path': f'result.{k}', 'code': 'type',
                                           'message': f'result.{k} must be an object'}])
        values[k] = dict(values.get(k) or {})
    return ReportResult(**values)


# --------------------------------------------------------------------------- FF-0452
# Step 4 S4 phase 2: a function-object report keeps what the dialog's table shows.
# Its QuantityResult drops the file and the per-file Time (extractFunctionObject
# labels by file only when there are several and keeps one time), so a dialog fed
# from results.reports.compute could not show its File / Quantity / Value rows.
# ReportResult gains ``file_rows``: the (file, quantity, value) rows of
# _quantity.outputRows (the S-COPY of the dialog's _outputRows), Time rows
# included; empty for every other kind.  Appended at the end: the lines above are
# register-cited (FF-H712).
@dataclass(frozen=True)
class _ReportResultWithFileRows(ReportResult):
    file_rows: tuple = ()


_ReportResultWithFileRows.__name__ = 'ReportResult'
_ReportResultWithFileRows.__qualname__ = 'ReportResult'
_ReportResultWithFileRows.__wrapped__ = ReportResult
ReportResult = _ReportResultWithFileRows
_RESULT_TUPLES = _RESULT_TUPLES + ('file_rows',)

_produceWithoutFileRows = _produce


async def _produceWithFileRows(job, kind, rid, options, planned, arg, resolution, over) -> ReportResult:
    import dataclasses
    captured = {}
    if (kind == 'functionObject' and isinstance(planned, qc.Plan)
            and getattr(planned, 'computeInPython', None) is None):
        extract, names = planned.extract, list(planned.foNames)

        def extractKeepingFileRows(outputs, overTime=False):
            captured['rows'] = tuple(tuple(r) for name in names if name in outputs
                                     for r in qc.outputRows(outputs[name]))
            return extract(outputs, overTime)

        planned = dataclasses.replace(planned, extract=extractKeepingFileRows)
    result = await _produceWithoutFileRows(job, kind, rid, options, planned, arg, resolution, over)
    if 'rows' in captured and isinstance(result, _ReportResultWithFileRows):
        result = dataclasses.replace(result, file_rows=captured['rows'])
    return result


_produceWithFileRows.__name__ = '_produce'
_produceWithFileRows.__qualname__ = '_produce'
_produceWithFileRows.__wrapped__ = _produceWithoutFileRows
_produce = _produceWithFileRows

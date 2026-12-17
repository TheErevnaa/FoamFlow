# -*- coding: utf-8 -*-
"""Rules of the Monitors page and its four dedicated dialogs, as plain functions
(work package S4-5). The dialogs (force_dialog, point_dialog, surface_dialog,
volume_dialog), the list rows (monitor_widget) and the page (monitors_page)
call these; the operations in ``ops.py`` call the same ones.

A monitor's settings travel as a values dict in the command's shape (texts as
typed; see :func:`values_of`). :func:`save` checks them in the dialogs' order
with the dialogs' texts (raising :class:`Refused`) and writes the monitor
through ``MonitorManager`` (one ``with CoreDB()`` each).
"""
from __future__ import annotations

import copy

from . import options as opt

KINDS = ('force', 'point', 'surface', 'volume', 'function_object')
DEDICATED = ('force', 'point', 'surface', 'volume')
COMPONENTS = {'magnitude': 1, 'x': 2, 'y': 4, 'z': 8, 'vector': 16}
INPUT_ERROR = 'Input Error'
NO_REGION = 'Select Point in a region'
NO_MESH = 'No mesh loaded. Open or load a mesh first.'


class Refused(Exception):
    """OK refused: ``str(self)`` is the dialog's message; ``field`` the parameter; ``code`` the command code."""

    def __init__(self, text: str, field: str = '', code: str = 'validation_failed', title=INPUT_ERROR, field_code=''):
        super().__init__(text)
        self.field, self.code, self.title, self.field_code = field, code, title, field_code or 'schema_refused'


# --------------------------------------------------------------------------- fields
def field_id(field) -> str | None:
    return None if field is None else f'{field.category.value}:{field.codeName}'


def field_of(fid):
    from foamflow.base.field import getFieldInstance
    category, _sep, code = str(fid).partition(':')
    return getFieldInstance(category, code)


def component_name(component) -> str:
    value = int(getattr(component, 'value', component))
    return next((n for n, v in COMPONENTS.items() if v == value), 'magnitude')


def component_of(name):
    from foamflow.base.constants import VectorComponent
    return VectorComponent(COMPONENTS[name])


def _velocity_id() -> str:
    from foamflow.base.field import VELOCITY
    return field_id(VELOCITY)


def surface_field_rule(report_type, fid, component: str):
    """What the surface dialog's field and component rows hold and allow for ``report_type``:
    (field id, field enabled, component, component enabled)."""
    from foamflow.base.field import FieldType
    from foamflow.openfoam.function_objects.surface_field_value import SurfaceReportType as T
    report_type = T(report_type)
    if report_type in (T.MASS_FLOW_RATE, T.VOLUME_FLOW_RATE, T.FLOW_SPLIT):  # AK P303: sums the flux
        return _velocity_id(), False, 'magnitude', False
    if report_type == T.AREA_NORMAL_AVERAGE:
        # FA-RH-3: v13 areaNormalAverage takes the whole vector field only
        # (surfaceFieldValue.C:465-490, other types FATAL surfaceFieldValueTemplates.C:381-386)
        if fid is None or field_of(fid).type != FieldType.VECTOR:
            fid = _velocity_id()
        return fid, True, 'vector', False
    vector = fid is not None and field_of(fid).type == FieldType.VECTOR
    return fid, True, component, vector


# --------------------------------------------------------------------------- read
def _manager():
    from foamflow.base.monitor.monitor import MonitorManager
    return MonitorManager


_NAMES = {'force': 'Force', 'point': 'Point', 'surface': 'Surface', 'volume': 'Volume',
          'function_object': 'FunctionObject'}


def new(kind: str, key: str = None):
    """A new monitor of ``kind`` as the dialog opens it (a fresh id and the first free name)."""
    m = getattr(_manager(), f'new{_NAMES[kind]}Monitor')
    return m(key) if kind == 'function_object' else m()


def stored(kind: str, uuid):
    return getattr(_manager(), f'get{_NAMES[kind]}Monitor')(uuid)


def kind_of(uuid) -> str | None:
    from foamflow.base.monitor.monitor import MonitorType
    found, _xpath = _manager().monitorXPath(uuid)
    return {MonitorType.FORCE: 'force', MonitorType.POINT: 'point', MonitorType.SURFACE: 'surface',
            MonitorType.VOLUME: 'volume', MonitorType.FUNCTION_OBJECT: 'function_object'}.get(found)


def _vec(v) -> list:
    return ['', '', ''] if v is None else [str(v.x), str(v.y), str(v.z)]  # DF-23: None = the blank pitch axis


def values_of(kind: str, data) -> dict:
    """What the dialog of ``kind`` shows for ``data`` (a monitor configuration), in the command's shape."""
    base = data.monitorBase
    out = {'name': base.name, 'write_interval': base.writeInterval,
           'write_control': getattr(base, 'writeControl', 'timeStep') or 'timeStep',
           'advanced': opt.advanced_values(kind, base.options)}
    if kind == 'force':
        d = data.forceDirection
        out.update(coefficients=bool(data.coefficients), specification_method=d.specificationMethod.value,
                   drag_direction=_vec(d.dragDirection), lift_direction=_vec(d.liftDirection),
                   pitch_axis=_vec(data.pitchAxisDirection), angle_of_attack=d.angleOfAttack,
                   angle_of_sideslip=d.angleOfSideslip, center_of_rotation=_vec(data.centerOfRotation),
                   region=data.region, boundaries=list(data.boundaries))
    elif kind == 'point':
        out.update(fixed_locations=bool(data.fixedLocations), interpolation_scheme=data.interpolationScheme,
                   field=field_id(data.field.field), field_component=component_name(data.field.component),
                   coordinate=_vec(data.coordinate), snap_onto_boundary=data.snapOntoBoundary or '0')
    elif kind == 'surface':
        out.update(report_type=data.reportType.value, field=field_id(data.field.field),
                   field_component=component_name(data.field.component),
                   surface=None if data.surface == '0' else data.surface)
    elif kind == 'volume':
        out.update(report_type=data.reportType.value, field=field_id(data.field.field),
                   field_component=component_name(data.field.component),
                   volume=None if data.volume == '0' else data.volume)
    return out


# --------------------------------------------------------------------------- checks
def name_refusal(name: str, stored_name) -> None:
    if not name:
        raise Refused('Enter Monitor Name.', 'name', field_code='empty')
    if name != stored_name and _manager().isExistingName(name):
        raise Refused('Name "{0}" already exist.'.format(name), 'name', 'conflict')


def head(kind: str, values: dict, stored_name) -> None:
    """The checks before the region: name, then the selection the kind needs."""
    name_refusal(str(values.get('name') or '').strip(), stored_name)
    if kind == 'force':
        if not values.get('boundaries'):
            raise Refused('Select Boundaries.', 'boundaries', field_code='empty')
        return
    if values.get('field') is None:
        raise Refused('Select Field.', 'field', field_code='empty')
    if kind == 'surface' and not values.get('surface'):
        raise Refused('Select Surface.', 'surface', field_code='empty')
    if kind == 'volume' and not values.get('volume'):
        raise Refused('Select Volume.', 'volume', field_code='empty')
    if kind == 'volume':  # FF-1114f: a czid or a zone name; an unknown zone is refused, never looked up
        from foamflow.coredb.cell_zone_db import CellZoneDB
        czid, why = CellZoneDB.resolveCellZone(values['volume'])
        if czid is None:
            raise Refused(why, 'volume', field_code='not_found')
        values['volume'] = czid


def region_of(kind: str, values: dict, region=None) -> str | None:
    """The region the monitor is in (the point's region is located by the caller, or given)."""
    from foamflow.coredb.boundary_db import BoundaryDB
    if kind == 'force':
        boundaries = values.get('boundaries') or []
        return values['region'] if values.get('region') is not None else (
            BoundaryDB.getBoundaryRegion(boundaries[0]) if boundaries else '')
    if kind == 'surface':
        return BoundaryDB.getBoundaryRegion(values['surface'])
    if kind == 'volume':
        from foamflow.coredb.cell_zone_db import CellZoneDB
        czid, why = CellZoneDB.resolveCellZone(values['volume'])  # FF-1114f: never look up an unknown zone
        if czid is None:
            raise Refused(why, 'volume', field_code='not_found')
        return CellZoneDB.getCellZoneRegion(czid)
    snap = values.get('snap_onto_boundary') or '0'
    if snap != '0':
        return BoundaryDB.getBoundaryRegion(snap)
    return region


def point_region_without_mesh(regions):
    """GG-511: a single-region case has only one region to hold a typed point (its name is
    '' for region0); with several regions the point must be located on the mesh."""
    regions = list(regions)
    return regions[0] if len(regions) == 1 else None


_PLACE = {'point': 'Point', 'surface': 'Surface', 'volume': 'Volume'}


def region_refusal(kind: str, field, region) -> None:
    from foamflow.base.constants import FieldCategory
    from foamflow.base.field import TEMPERATURE
    from foamflow.base.material.material import Phase
    from foamflow.coredb.region_db import RegionDB
    from foamflow.coredb.scalar_model_db import UserDefinedScalarsDB
    if RegionDB.getPhase(region) == Phase.SOLID and field != TEMPERATURE:
        solid_field_refusal(field, region)   # FF-1117r: a solidDisplacement region writes D too
    if field.category == FieldCategory.USER_SCALAR and region != UserDefinedScalarsDB.getRegion(field.codeName):
        raise Refused(f'The region where the scalar field is configured does not contain selected {_PLACE[kind]}.',
                      'field', 'not_applicable')


# --------------------------------------------------------------------------- the save
def _pvec(texts, name):
    from foamflow.base.xml_helper import Vector
    from foamflow_core.pfloat import PFloat
    return Vector(*[PFloat(str(t), name=name) for t in texts])


def _monitor_field(values):
    from foamflow.base.monitor.monitor import MonitorField
    from foamflow.base.field import getFieldInstance
    f = field_of(values['field'])
    return MonitorField(field=getFieldInstance(f.category, f.codeName), component=component_of(
        values.get('field_component') or 'magnitude'))


def build(kind: str, values: dict, base, region):
    """The configuration to store (ValueError for a text that is not a valid entry)."""
    from foamflow.base.monitor.monitor import (ForceDirection, ForceMonitorConfiguration,
                                               PointMonitorConfiguration, SurfaceMonitorConfiguration,
                                               VolumeMonitorConfiguration)
    base = copy.deepcopy(base)
    base.name = str(values['name']).strip()
    base.writeControl = values.get('write_control') or 'timeStep'
    base.options = opt.read_advanced(kind, base.writeControl, values.get('advanced'))
    base.writeInterval = opt.parse_write_interval(values['write_interval'], 'Write Interval', base.writeControl)
    if kind == 'force':
        from foamflow.base.base import DirectionSpecificationMethod
        from foamflow_core.pfloat import PFloat
        direction = ForceDirection(
            specificationMethod=DirectionSpecificationMethod(values['specification_method']),
            dragDirection=_pvec(values['drag_direction'], 'Drag Direction'),
            liftDirection=_pvec(values['lift_direction'], 'Lift Direction'))
        if direction.specificationMethod == DirectionSpecificationMethod.AOA_AOS:
            direction.angleOfAttack = str(PFloat(values['angle_of_attack'], 'Angle of Attack'))
            direction.angleOfSideslip = str(PFloat(values['angle_of_sideslip'], 'Angle of Sideslip'))
        from foamflow.base.xml_helper import Vector
        c = values['center_of_rotation']
        center = Vector(PFloat(str(c[0]), name='Center of Rotation X'), PFloat(str(c[1]), name='Center of Rotation Y'),
                        PFloat(str(c[2]), name='Center of Rotation Z'))
        return ForceMonitorConfiguration(monitorBase=base, forceDirection=direction, centerOfRotation=center,
                                         region=region, boundaries=list(values['boundaries']),
                                         coefficients=bool(values['coefficients']),
                                         pitchAxisDirection=_pvec(values['pitch_axis'], 'Pitch Axis'))  # FA-RL9-4
    if kind == 'point':
        from foamflow.base.xml_helper import Vector
        from foamflow_core.pfloat import PFloat
        c = values['coordinate']
        coordinate = Vector(PFloat(str(c[0]), name='Coordinate X'), PFloat(str(c[1]), name='Coordinate Y'),
                            PFloat(str(c[2]), name='Coordinate Z'))
        return PointMonitorConfiguration(monitorBase=base, field=_monitor_field(values), coordinate=coordinate,
                                         snapOntoBoundary=values.get('snap_onto_boundary') or '0', region=region,
                                         fixedLocations=bool(values['fixed_locations']),
                                         interpolationScheme=values.get('interpolation_scheme') or 'cell')
    if kind == 'surface':
        from foamflow.openfoam.function_objects.surface_field_value import SurfaceReportType
        return SurfaceMonitorConfiguration(monitorBase=base, reportType=SurfaceReportType(values['report_type']),
                                           field=_monitor_field(values), surface=values['surface'])
    from foamflow.openfoam.function_objects.vol_field_value import VolumeReportType
    return VolumeMonitorConfiguration(monitorBase=base, reportType=VolumeReportType(values['report_type']),
                                      field=_monitor_field(values), volume=values['volume'])


def checks(kind: str, values: dict, stored_name, region=None) -> str | None:
    """Every check before the parse, in the dialog's order; returns the region."""
    head(kind, values, stored_name)
    region = region_of(kind, values, region)
    if kind == 'point' and region is None:
        raise Refused(NO_REGION, 'coordinate', 'precondition_failed', title='Input Erropr')
    if kind != 'force':
        region_refusal(kind, field_of(values['field']), region)
    return region


def save(kind: str, values: dict, base, is_new: bool, region=None):
    """Check and store a dedicated monitor; returns the stored configuration. Raises Refused."""
    if kind == 'surface' and values.get('report_type'):
        values = surface_values(values)
    region = checks(kind, values, base.name, region)
    try:
        data = build(kind, values, base, region)
        m = _manager()
        getattr(m, f'{"add" if is_new else "update"}{_NAMES[kind]}Monitor')(data)
    except ValueError as e:
        raise Refused(str(e)) from e
    return data


def surface_values(values: dict) -> dict:
    """The surface dialog's field rows as its report type sets them (the command's coercion)."""
    fid, _fe, comp, _ce = surface_field_rule(values['report_type'], values.get('field'),
                                             values.get('field_component') or 'magnitude')
    return {**values, 'field': fid, 'field_component': comp}


# --------------------------------------------------------------------------- list rows (monitor_widget)
def row(kind: str, data) -> dict:
    """The name and description a monitor row shows."""
    from foamflow.coredb.boundary_db import BoundaryDB
    base = data.monitorBase
    if kind == 'force':
        region = f' ({data.region})' if data.region else ''
        label = f'{base.name}{region}'
        text = f'Force on {len(data.boundaries)} Boundaries including {BoundaryDB.getBoundaryName(data.boundaries[0])}'
    elif kind == 'point':
        label = f'{base.name}'
        text = f'{data.field.displayText()} on Point ({data.coordinate.x}, {data.coordinate.y}, {data.coordinate.z})'
    elif kind == 'surface':
        from foamflow.openfoam.function_objects.surface_field_value import SurfaceReportType, surfaceReportTypeText
        title = surfaceReportTypeText(data.reportType)  # AH MON P1-08: honest weighting names
        if data.reportType not in (SurfaceReportType.MASS_FLOW_RATE, SurfaceReportType.VOLUME_FLOW_RATE):
            title += ' ' + data.field.displayText()
        region = BoundaryDB.getBoundaryRegion(data.surface)
        label = f'{base.name}' + (f' ({region})' if region else '')
        text = f'{title} on Surface {BoundaryDB.getBoundaryName(data.surface)}'
    elif kind == 'volume':
        from foamflow.coredb.cell_zone_db import CellZoneDB
        from foamflow.coredb.monitor_db import MonitorDB
        known = CellZoneDB.resolveCellZone(data.volume)[0] == str(data.volume)  # FF-1114f: a gone zone
        region = CellZoneDB.getCellZoneRegion(data.volume) if known else ''
        label = f'{base.name}' + (f' ({region})' if region else '')
        zone = CellZoneDB.getCellZoneName(data.volume) if known else f'(missing cell zone {data.volume})'
        text = (f'{MonitorDB.volumeReportTypeToText(data.reportType)} {data.field.displayText()} '
                f'on Volume {zone}')
    else:
        from foamflow.openfoam.function_objects.registry import get_function_object_registry
        spec = get_function_object_registry().get(data.functionObjectKey)
        details = []
        if data.fields:
            details.append('fields: ' + ', '.join(data.fields))
        if data.patches:
            details.append(f'patches: {len(data.patches)}')
        label = f'{base.name}' + (f' ({data.region})' if data.region else '')
        text = f'{spec.display_name}' + (f' - {"; ".join(details)}' if details else '')
    return {'kind': kind, 'id': str(base.uuid), 'name': base.name, 'label': label, 'text': text,
            'enabled': bool(_manager().isEnabled(base.uuid))}


def monitors() -> list:
    """Every monitor in the page's order: (kind, configuration)."""
    m = _manager()
    out = []
    for kind, getter in (('force', m.getForceMonitors), ('point', m.getPointMonitors),
                         ('surface', m.getSurfaceMonitors), ('volume', m.getVolumeMonitors),
                         ('function_object', m.getFunctionObjectMonitors)):
        out += [(kind, d) for d in getter()]
    return out


def remove(kind: str, uuid) -> None:
    getattr(_manager(), f'remove{_NAMES[kind]}Monitor')(uuid)


def set_enabled(uuid, on: bool) -> tuple:
    """Persist the Enabled box: (refusal or '', the stored state)."""
    m = _manager()
    try:
        m.setEnabled(uuid, bool(on))
    except Exception as exc:  # noqa: BLE001 -- store refused (e.g. a typed kind on schema v63)
        import logging
        logging.getLogger(__name__).warning('monitor %s: enable/disable refused: %s', uuid, exc)
        return str(exc), bool(m.isEnabled(uuid))
    return '', bool(on)


def is_enabled(uuid) -> bool:
    return True if uuid is None else bool(_manager().isEnabled(uuid))


def remove_question(name) -> str:
    return 'Remove "{}"?'.format(name)


# --------------------------------------------------------------------------- the Add menu
ACTION_KINDS = {'Forces': 'force', 'Points': 'point', 'Surfaces': 'surface', 'Volumes': 'volume'}
NOT_WIRED = 'Registry-backed function object. GUI editor is not wired yet.'


def any_rigid_bodies() -> bool:
    from foamflow.coredb import coredb
    from foamflow.openfoam.function_objects.rigid_body_forces import rigidBodies
    regions = coredb.CoreDB().getRegions() if coredb.loaded() else ['']
    return any(rigidBodies(rname) for rname in regions)


def is_offered(key: str) -> bool:
    from foamflow.openfoam.function_objects.module_offer import isOffered
    return bool(isOffered(key))


def add_menu() -> list:
    """The Add menu: [{'group', 'actions': [{'text', 'kind', 'key', 'tooltip', 'enabled', 'offered'}]}].
    ``offered`` is None for an entry the offer rule does not hide; ``enabled`` False for one that opens nothing."""
    from foamflow.openfoam.function_objects.registry import get_function_object_registry
    groups = []
    for group_name, specs in get_function_object_registry().monitor_groups().items():
        actions, added = [], set()
        for spec in specs:
            action_name = spec.gui.monitor_action
            if action_name and action_name in ACTION_KINDS:
                if action_name in added:
                    continue
                names = sorted(s.display_name for s in specs if s.gui.monitor_action == action_name)
                actions.append({'text': action_name, 'kind': ACTION_KINDS[action_name], 'key': None,
                                'tooltip': 'Creates monitor function objects: {0}'.format(', '.join(names)),
                                'enabled': True, 'offered': None})
                added.add(action_name)
            elif spec.writer_functions.get('monitor'):
                actions.append({'text': spec.display_name, 'kind': 'function_object', 'key': spec.key,
                                'tooltip': spec.description,
                                'enabled': any_rigid_bodies() if spec.key == 'rigidBodyForces' else True,
                                'offered': is_offered(spec.key)})
            else:
                actions.append({'text': spec.display_name, 'kind': None, 'key': spec.key, 'tooltip': NOT_WIRED,
                                'enabled': False, 'offered': None})
        groups.append({'group': group_name, 'actions': actions})
    return groups


# --------------------------------------------------------------------------- the Function Objects page
ALL = 'All'
CATALOGUE_COLUMNS = ('Name', 'Type', 'Category', 'Scope', 'Workflows', 'Required Inputs', 'Output', 'GUI')


def library():
    """The read-only OpenFOAM 13 function object library the catalogue rules read."""
    from foamflow.openfoam.function_objects.registry import get_function_object_registry
    return get_function_object_registry()


def catalogue_filters() -> dict:
    from foamflow.openfoam.function_objects.registry import get_function_object_registry
    items = get_function_object_registry().all()
    return {'workflows': [ALL] + sorted({w for item in items for w in item.workflows}),
            'categories': [ALL] + sorted({item.category for item in items})}


def _gui_status(item) -> str:
    if item.key in {'fieldMinMax', 'fieldAverage', 'power'}:
        return 'Monitor & Report'
    if item.key == 'cutLayerAverage':
        return 'Report'
    if item.gui.monitor_action:
        return 'Monitor: {0}'.format(item.gui.monitor_action)
    in_dialog = 'monitor' in item.workflows and bool(item.writer_functions.get('monitor'))  # FA-A29-7
    if in_dialog:
        return 'Monitor & Report' if item.gui.report_button else 'Monitor'
    if item.gui.report_button:
        return 'Report'
    return 'Registry'


def catalogue(workflow: str = ALL, category: str = ALL) -> list:
    """The rows of the read-only function object library for the two filters:
    [{'key', 'cells': [8 texts], 'description'}]."""
    from foamflow.openfoam.function_objects.registry import get_function_object_registry
    items = get_function_object_registry().all()
    if workflow != ALL:
        items = [item for item in items if item.supports_workflow(workflow)]
    if category != ALL:
        items = [item for item in items if item.category == category]
    return [{'key': item.key, 'description': item.description,
             'cells': [item.display_name, item.type, item.category, item.scope, ', '.join(item.workflows),
                       ', '.join(item.required_inputs) if item.required_inputs else '', item.output_path,
                       _gui_status(item)]} for item in items]


# --------------------------------------------------------------------------- choices of the dialogs
def field_choices(kind: str) -> list:
    """[(text, field id)] of the field combo of the point / surface / volume dialog (P-RMEX-23:
    static p beside p_rgh; X1a: surface and volume also offer the saved expressions)."""
    from foamflow.openfoam.solver_field import reportFields
    out = [(f.text, field_id(f)) for f in reportFields(False)]
    if kind in ('surface', 'volume'):
        from foamflow.base.expression.expression import ExpressionManager
        from foamflow.base.field import ExpressionField
        out += [(f.text, field_id(f)) for f in (ExpressionField(x.uuid) for x in ExpressionManager.getExpressions())]
    return out


def report_types(kind: str) -> list:
    """[(value, text)] of the Report Type combo of the surface / volume dialog."""
    if kind == 'surface':
        from foamflow.openfoam.function_objects.surface_field_value import (offeredSurfaceReportTypes,
                                                                             surfaceReportTypeText)
        return [(t.value, surfaceReportTypeText(t)) for t in offeredSurfaceReportTypes()]
    from foamflow.coredb.monitor_db import MonitorDB
    from foamflow.openfoam.function_objects.vol_field_value import VolumeReportType
    return [(t.value, MonitorDB.volumeReportTypeToText(t)) for t in VolumeReportType]


def specification_methods() -> list:
    from foamflow.base.base import DirectionSpecificationMethod
    return [m.value for m in DirectionSpecificationMethod]


# --------------------------------------------------------------------------- FF-0373 / FF-0374
# checks and build above keep their place (lines cited by the register); the
# module-tail versions below replace them for every caller (save looks them up).
_checks_titled_erropr = checks
_build_parsing_disabled_interval = build


def checks(kind: str, values: dict, stored_name, region=None) -> str | None:     # noqa: F811
    """Every check before the parse, in the dialog's order; returns the region.
    FF-0373: a point outside every region is refused under the title 'Input Error'."""
    head(kind, values, stored_name)
    region = region_of(kind, values, region)
    if kind == 'point' and region is None:
        raise Refused(NO_REGION, 'coordinate', 'precondition_failed', title=INPUT_ERROR)
    if kind != 'force':
        region_refusal(kind, field_of(values['field']), region)
    return region


def build(kind: str, values: dict, base, region):     # noqa: F811
    """The configuration to store (ValueError for a text that is not a valid entry).
    FF-0374: under a write control that takes no interval (runTimes: the dialog
    disables the box; writeTime/outputTime read it, timeControl.C:126-129) the Write
    Interval text is not read;
    the monitor keeps the interval it had."""
    control = values.get('write_control') or 'timeStep'
    if opt.interval_enabled(control):
        return _build_parsing_disabled_interval(kind, values, base, region)
    kept = copy.deepcopy(base.writeInterval)
    # '1' stands in for the unread box; the kept interval replaces it below
    data = _build_parsing_disabled_interval(kind, dict(values, write_interval='1'), base, region)
    data.monitorBase.writeInterval = kept
    return data


checks.__wrapped__ = _checks_titled_erropr
build.__wrapped__ = _build_parsing_disabled_interval


# --------------------------------------------------------------------------- DF-23 (GW.6 gap, owner yes 2026-12-07)
# The force monitor's pitch axis starts blank: OpenFOAM 13 forceCoeffs reads pitchAxis with no default
# (forceCoeffs.C:167-168). While the coefficients (the companion forceCoeffs) are on, OK refuses it blank or zero
# with the reason and what is accepted (force_coeffs.pitchAxisRefusal; an in-plane axis is accepted, owner
# 2026-12-09); nothing replaces it. With the coefficients off forceCoeffs is not written and the blank is stored.
# build and save above keep their place (lines cited by the register); save looks build up at call time.
_build_without_pitch_axis_rule = build


def _texts_blank(texts) -> bool:
    return all(str(t).strip() == '' for t in texts)


def pitch_axis_refusal(values: dict) -> None:
    """Raise Refused when the force monitor ``values`` (the command's shape) cannot store its pitch axis;
    ValueError (the PFloat text) for a direction that is not three numbers, as build gives it."""
    from foamflow.openfoam.function_objects.force_coeffs import pitchAxisRefusal
    pitch = values.get('pitch_axis') or ['', '', '']
    if not values.get('coefficients', True):
        if not _texts_blank(pitch):
            _pvec(pitch, 'Pitch Axis')  # a typed axis is still three numbers
        return
    drag = _pvec(values['drag_direction'], 'Drag Direction')
    lift = _pvec(values['lift_direction'], 'Lift Direction')
    axis = None if _texts_blank(pitch) else _pvec(pitch, 'Pitch Axis').toFloatList()
    if refusal := pitchAxisRefusal(axis, drag.toFloatList(), lift.toFloatList()):
        raise Refused(refusal, 'pitch_axis', field_code='empty' if axis is None else 'schema_refused')


def build(kind: str, values: dict, base, region):     # noqa: F811
    """The configuration to store (ValueError for a text that is not a valid entry; Refused for the DF-23
    pitch axis). A blank pitch axis is stored as None (only with the coefficients off)."""
    if kind != 'force':
        return _build_without_pitch_axis_rule(kind, values, base, region)
    pitch_axis_refusal(values)
    pitch = values.get('pitch_axis') or ['', '', '']
    if not _texts_blank(pitch):
        return _build_without_pitch_axis_rule(kind, values, base, region)
    data = _build_without_pitch_axis_rule(kind, dict(values, pitch_axis=['0', '0', '1']), base, region)
    data.pitchAxisDirection = None  # '0 0 1' stood in for the blank row only to pass the parse above
    return data


build.__wrapped__ = _build_without_pitch_axis_rule


def drag_cross_lift(values: dict) -> list:
    """The texts of unit(drag x lift) for the force monitor ``values``: what "Set drag x lift" fills into the
    Pitch Axis row (OK stores it through the monitor's own operation). Raises Refused when drag or lift is not
    three numbers, zero, or the two are parallel."""
    from foamflow.openfoam.function_objects.force_coeffs import axisComponentText, dragCrossLift
    try:
        drag = _pvec(values['drag_direction'], 'Drag Direction').toFloatList()
        lift = _pvec(values['lift_direction'], 'Lift Direction').toFloatList()
        return [axisComponentText(c) for c in dragCrossLift(drag, lift)]
    except ValueError as e:
        raise Refused(str(e), 'pitch_axis') from e


# --------------------------------------------------------------------------- fx11 (guard C3, after the DF-23 rework)
# While the coefficients are on, the case writer carries the pitch axis with the drag / lift pair
# (force_coeffs.carryPitchAxis) and refuses a zero direction (forceCoeffs.C:161-165) and, in the angle-of-attack mode,
# a parallel pair at Generate. OK refuses them here with the same text (force_coeffs.forceFrameRefusal). build looks
# pitch_axis_refusal up at call time, so the dialog's OK and monitors.force.create / .edit get it from here.
# Appended: no cited line moves.
_pitch_axis_refusal_before_fx11 = pitch_axis_refusal


def pitch_axis_refusal(values: dict) -> None:  # noqa: F811 -- fx11 end-of-file override
    """:func:`_pitch_axis_refusal_before_fx11`, then (coefficients on) Refused when a drag / lift direction is zero,
    or the pair is parallel in the angle-of-attack mode, naming the direction to change."""
    from foamflow.base.base import DirectionSpecificationMethod
    from foamflow.openfoam.function_objects.force_coeffs import forceFrameRefusal
    _pitch_axis_refusal_before_fx11(values)
    if not values.get('coefficients', True):
        return
    drag = _pvec(values['drag_direction'], 'Drag Direction').toFloatList()
    lift = _pvec(values['lift_direction'], 'Lift Direction').toFloatList()
    turned = (values.get('specification_method') or DirectionSpecificationMethod.DIRECT.value) \
        == DirectionSpecificationMethod.AOA_AOS.value
    if found := forceFrameRefusal(drag, lift, turned=turned):
        raise Refused(found[1], f'{found[0]}_direction')


pitch_axis_refusal.__wrapped__ = _pitch_axis_refusal_before_fx11


def solid_field_refusal(field, region) -> None:
    """FF-1117r: refuse a non-temperature field in a solid region.  A region solved by solidDisplacement
    also offers what v13 writes there (D, solidDisplacement.C:81-91); a heat-only solid offers only T."""
    solid = solid_region_fields(region)
    if not solid:
        raise Refused('Only temperature field can be configured for Solid Region.', 'field', 'not_applicable')
    if field not in solid:
        raise Refused('A solid region solved by solidDisplacement offers only: '
                      + ', '.join(f.text for f in solid) + '.', 'field', 'not_applicable')


def solid_region_fields(region) -> list:
    """FF-1117r: the fields a run-time monitor can read in a solid region solved by solidDisplacement:
    T (solidDisplacement.C constructs it MUST_READ AUTO_WRITE) and D (:81-91); sigma / sigmaEq exist only
    inside postSolve at write times (solver_field.POST_SOLVE_ONLY_REASON).  [] for a heat-only solid."""
    from foamflow.base.field import DISPLACEMENT, TEMPERATURE
    from foamflow.openfoam import solver_field
    if (region or '') not in [r or '' for r in solver_field.structuralRegions()]:
        return []
    out = [TEMPERATURE]
    out += [f for f in solver_field.getAvailableFields(False, region)
            if f not in out and f not in solver_field.POST_SOLVE_ONLY_FIELDS]
    return out if DISPLACEMENT in out else out + [DISPLACEMENT]

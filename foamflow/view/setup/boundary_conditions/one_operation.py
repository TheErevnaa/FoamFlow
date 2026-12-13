# -*- coding: utf-8 -*-
"""BND2 B1 (owner, 2026-11-19): a boundary dialog's OK as ONE writing operation.

The dialog reads its controls and its embedded widgets into the values and the
groups of ``boundary.fields.set`` and makes the one call (VF2: one operation per
OK); the operation checks every part and writes them in its one transaction, all
or nothing.

The embedded input widgets (species, volume fractions, user-defined scalars) queue
the operation an API client calls for them (``input_route``) on the writer they are
given. Given a :class:`GroupWriter`, nothing is written: the queued calls become the
call's groups. A widget that answers with a store write instead (its former body:
a store state its operation does not take) leaves the GroupWriter not convertible
(``groups()`` is None); the dialog then saves on its former one-transaction body,
as the input widgets themselves do.
"""
from __future__ import annotations

from typing import Optional

from foamflow.coredb.coredb_writer import CoreDBWriter, FunctionCall

OP_ID = 'boundary.fields.set'
_INPUT_GROUPS = {'inputs.species.set': 'species', 'inputs.volume_fractions.set': 'volume_fractions',
                 'inputs.scalars.set': 'scalars'}


def routable() -> bool:
    """A project is open: the dialog's OK goes through the operation."""
    from foamflow.view.widgets import input_route
    return input_route.project_open()


class GroupWriter(CoreDBWriter):
    """The writer the embedded input widgets queue their operation calls on; never written."""

    def __init__(self, bcid):
        super().__init__()
        self._bcid = int(bcid)

    def groups(self) -> Optional[dict]:
        """{group: values} of the queued input calls; None when an item is not one."""
        from foamflow.view.widgets import input_route
        out: dict = {}
        for item in self._items:
            if not isinstance(item, FunctionCall) or item._function is not input_route._call:
                return None
            op_id, params = item._args
            group = _INPUT_GROUPS.get(op_id)
            target = params.get('target') or {}
            if group is None or target.get('kind') != 'boundary' or int(target.get('bcid', -1)) != self._bcid:
                return None
            if group == 'species':
                part = {k: params[k] for k in ('values', 'enabled') if k in params}
                out.setdefault('species', {})[str(params.get('mixture'))] = part
            else:
                out.setdefault(group, {}).update(params.get('values') or {})
        return out

    def write(self):                                   # never written: the operation writes
        raise RuntimeError('a GroupWriter is read by its dialog, never written')


def applicable(bcid, group, values: dict) -> dict:
    """``values`` without the fields that do not apply (as the dialog hides them):
    the operation refuses a value given for a field that does not apply."""
    from foamflow.coredb import coredb
    from foamflow.commands.boundary import applies as _applies, fields as _fields
    db = coredb.CoreDB()
    ctx = _applies.context(db, bcid)
    table = _fields.table_for(ctx['type'], group)
    if table is None:
        return dict(values)
    merged = {**_fields.read(db, ctx, table), **values}
    on = _fields.applies(table, merged, _fields.env_of(db, ctx))
    return {k: v for k, v in values.items() if on.get(k, True)}


def turbulence_values(widget) -> Optional[dict]:
    """The turbulence widget's values for group turbulence (None: no turbulence group shown)."""
    values = getattr(widget, '_values', None)
    if values is None:
        return None
    from foamflow.coredb import coredb
    from foamflow.commands.boundary import turbulence as _turbulence
    out = dict(values())
    if not _turbulence.is_transition_sst(coredb.CoreDB()):
        for key in ('intermittency', 'momentumThicknessRe'):
            out.pop(key, None)
    return out


def _rows(table):
    return None if table is None else [list(r) for r in table.data()]


def temperature_of_data(data) -> Optional[dict]:
    """Group temperature of the widget's ``data()`` (the velocity inlet hosts; None: energy off)."""
    if data is None:
        return None
    from foamflow.commands.boundary import temperature as _t
    profile = data.profile.value
    out = {'profile': profile}
    if profile in (_t.CONSTANT, _t.OUTLET_MAPPED):
        out['constant'] = '' if data.constant is None else str(data.constant)
    if profile == _t.OUTLET_MAPPED:
        out['outlet_patch'] = data.outletPatch or ''
    elif profile == _t.SPATIAL and data.spatialDistribution is not None:
        out['spatial_distribution'] = _rows(data.spatialDistribution)
    elif profile == _t.TEMPORAL:
        temporal = data.temporalDistribution
        spec = temporal.specification.value if temporal is not None and temporal.specification is not None else None
        out['temporal_specification'] = spec
        if spec == _t.PIECEWISE and temporal.piecewiseLinear is not None:
            out['piecewise_linear'] = _rows(temporal.piecewiseLinear)
        elif spec == _t.POLYNOMIAL and temporal.polynomial is not None:
            out['polynomial'] = str(temporal.polynomial)
    return out


def temperature_of_widget(widget) -> Optional[dict]:
    """Group temperature of the widget as it shows (the hosts that queue it; None: energy off)."""
    if not getattr(widget, '_on', False):
        return None
    from foamflow.commands.boundary import temperature as _t
    profile, mapped, spec, spatial, piecewise, polynomial, outlet = widget._distribution()
    out = {'profile': profile}
    if profile == _t.CONSTANT:
        out['constant'] = widget._ui.temperature.text()
    elif profile == _t.OUTLET_MAPPED:
        out['constant'] = mapped
        out['outlet_patch'] = outlet
    elif profile == _t.SPATIAL and spatial is not None:
        out['spatial_distribution'] = [list(r) for r in spatial]
    elif profile == _t.TEMPORAL:
        out['temporal_specification'] = spec
        if spec == _t.PIECEWISE and piecewise is not None:
            out['piecewise_linear'] = [list(r) for r in piecewise]
        elif spec == _t.POLYNOMIAL and polynomial is not None:
            out['polynomial'] = str(polynomial)
    return out


def species_of_data(data) -> Optional[dict]:
    """Group species of the species widget's ``data()`` (the host's own mixture)."""
    if data is None:
        return None
    return {str(data.mid): {'values': {str(s.mid): s.value for s in data.ratios}}}


def scalars_of_data(rows) -> Optional[dict]:
    if rows is None:
        return None
    return {str(s.scalarID): s.value for s in rows}


def phase_inlets_of(widget) -> Optional[dict]:
    """Group phase_inlets of the per-phase inlet widget (None: not multiphaseEuler)."""
    if widget is None or not getattr(widget, '_on', False):
        return None
    return {'velocities' if widget._velocity else 'flow_rates': widget._values()}


def mapped_patch_of(mesh_type: str, data: dict) -> dict:
    """Group mapped_patch of the Mapped dialog's ``mappingData()``."""
    from foamflow.commands.boundary import mapped as _mapped
    out = {'neighbour_region': data['neighbourRegion']}
    if mesh_type == 'mapped':
        out.update(neighbour_patch=data['neighbourPatch'], method=data['method'])
    else:
        out['offset_mode'] = data['offsetMode']
        if data['offsetMode'] == 'direction':
            out.update({a: str(v) for a, v in zip(_mapped.AXES, data['offset'])})
        else:
            out['distance'] = data['distance']
    return out


def call(op_id: str, bcid, values: dict, groups: dict) -> Optional[str]:
    """The one call (``op_id``: OP_ID, named by the dialog); the refusal's text
    (as the window shows it), or None."""
    from foamflow.commands.boundary import window_save
    from foamflow.commands.errors import CommandError
    from foamflow.commands.session import session
    try:
        session().call(op_id, {'bcid': int(bcid), 'values': values, 'groups': groups}, raw=True)
    except CommandError as e:
        return window_save.refusal_text(e)
    return None


__all__ = ['OP_ID', 'routable', 'GroupWriter', 'applicable', 'turbulence_values', 'temperature_of_data',
           'temperature_of_widget', 'species_of_data', 'scalars_of_data', 'phase_inlets_of', 'mapped_patch_of',
           'call']

# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
def say(message) -> str:
    """The text the window shows for a refusal: a number-conversion refusal in the one form (the
    field, why, what to enter), as the operation answers it to an API caller (numbers.reword)."""
    from foamflow.commands.boundary.numbers import reword
    return reword(str(message) if message is not None else '')


__all__ = __all__ + ['say']

# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
def warnings_text(result) -> str:
    """The warnings boundary.fields.set accepted a value with (the v13 value rule: OpenFOAM 13 runs
    with it but the physics breaks), one per line, as the API answers them; '' when none."""
    if not isinstance(result, dict):
        return ''
    return '\n'.join(str(w.get('message') or '') for w in (result.get('warnings') or []) if isinstance(w, dict))


__all__ = __all__ + ['warnings_text']


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# one_operation.call answers the refusal only; the warnings of an accepted call are kept for the
# window (one_path.take_warnings), the texts the API answers in the result's ``warnings``.
_call_without_warnings = call


def call(op_id: str, bcid, values: dict, groups: dict) -> Optional[str]:      # noqa: F811
    from foamflow.commands.boundary import window_save
    from foamflow.commands.errors import CommandError
    from foamflow.commands.session import session
    from . import one_path
    try:
        result = session().call(op_id, {'bcid': int(bcid), 'values': values, 'groups': groups}, raw=True)
    except CommandError as e:
        return window_save.refusal_text(e)
    one_path.note_warnings(result)
    return None


call.__wrapped__ = _call_without_warnings


async def show_warnings(dialog) -> None:
    """The warnings of the dialog's accepted call (one_path.take_warnings), in one box; nothing
    when there are none."""
    from widgets.async_message_box import AsyncMessageBox
    from . import one_path
    text = one_path.take_warnings()
    if text:
        await AsyncMessageBox().information(dialog, dialog.tr('Warning'), text)


__all__ = __all__ + ['show_warnings']


def with_warnings(accept):
    """``accept`` (a dialog's asyncSlot OK) followed by the warnings its accepted call answered."""
    import functools
    import inspect
    import qasync
    inner = inspect.unwrap(accept)

    @qasync.asyncSlot()
    @functools.wraps(inner)
    async def _accept(self):
        from . import one_path
        one_path.take_warnings()
        await inner(self)
        await show_warnings(self)

    return _accept


__all__ = __all__ + ['with_warnings']


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# A dialog that still runs its own checks before the operation shows their texts in the one form
# (say): its module's AsyncMessageBox is RewordingMessageBox, so the window reads what the API answers.
def _rewording_box():
    from widgets.async_message_box import AsyncMessageBox

    class RewordingMessageBox(AsyncMessageBox):
        def information(self, parent, title, text, *args, **kwargs):
            return super().information(parent, title, say(text), *args, **kwargs)
    return RewordingMessageBox


RewordingMessageBox = _rewording_box()
__all__ = __all__ + ['RewordingMessageBox']


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# with_warnings: the OK under the slot is the one that shows the warnings, so whatever runs the OK's
# coroutine (inspect.unwrap of the slot) shows them too; the dialog's own OK stays reachable as
# ``__inner__``. (Before, functools.wraps chained __wrapped__ through to the dialog's OK, so an
# unwrapped run skipped the warnings.)
def with_warnings(accept):      # noqa: F811
    """``accept`` (a dialog's asyncSlot OK) followed by the warnings its accepted call answered."""
    import inspect
    import qasync
    inner = inspect.unwrap(accept)

    async def _accept(self):
        from . import one_path
        one_path.take_warnings()
        await inner(self)
        await show_warnings(self)

    _accept.__name__, _accept.__qualname__, _accept.__doc__ = inner.__name__, inner.__qualname__, inner.__doc__
    _accept.__inner__ = inner
    return qasync.asyncSlot()(_accept)


# ------------------------------------------------------- BND2 phase 3 (owner, 2026-11-19; module tail)
# the phase temperature widget queues 'inputs.phase_temperature.set' on the GroupWriter too
_INPUT_GROUPS['inputs.phase_temperature.set'] = 'phase_temperature'


# ------------------------------------------------------- FF-0459 (BND2, 2026-11-19; module tail)
def queued_call(op_id, params, db=None):
    """A writer item that runs ``op_id`` through the session (nested in the writer's transaction, as
    input_route's calls are); a refusal becomes the text the window shows (a writer error)."""
    from foamflow.commands.boundary import window_save
    from foamflow.commands.errors import CommandError
    from foamflow.commands.session import session
    try:
        return session().call(op_id, params, raw=True)
    except CommandError as e:
        raise ValueError(window_save.refusal_text(e)) from None


def queue_on(writer, op_id, params) -> bool:
    """Queue ``op_id`` on ``writer`` when the open project's operation can take it (True), else False:
    the caller keeps its former body (no project, or not a batch writer)."""
    from foamflow.view.widgets import input_route
    if not input_route.can_queue(writer):
        return False
    writer.callFunction(queued_call, (op_id, params), op_id)
    return True


__all__ = __all__ + ['queued_call', 'queue_on']


# ------------------------------------------------------- HO3 lane W5 (owner decision 2026-12-07, item 3; module tail)
# A dialog may add operation parameters beyond {bcid, values, groups} for the length of its OK: the Velocity
# Inlet dialog passes ``opening_flow_rate`` (the flow rate its "Fill velocity" filled from) so the operation
# records it (commands/boundary/fields.py, W5 block): one code path for the person and the API.
import contextvars as _contextvars  # noqa: E402

EXTRA_PARAMS: '_contextvars.ContextVar[dict]' = _contextvars.ContextVar('one_operation_extra_params', default={})
_call_without_extra_params = call


def call(op_id: str, bcid, values: dict, groups: dict) -> Optional[str]:      # noqa: F811
    extra = dict(EXTRA_PARAMS.get() or {})
    if not extra:
        return _call_without_extra_params(op_id, bcid, values, groups)
    from foamflow.commands.boundary import window_save
    from foamflow.commands.errors import CommandError
    from foamflow.commands.session import session
    from . import one_path
    try:
        result = session().call(op_id, {'bcid': int(bcid), 'values': values, 'groups': groups, **extra}, raw=True)
    except CommandError as e:
        return window_save.refusal_text(e)
    one_path.note_warnings(result)
    return None


call.__wrapped__ = _call_without_extra_params
__all__ = __all__ + ['EXTRA_PARAMS']


def viscoelastic_stress_of(dialog) -> Optional[dict]:
    """Group viscoelastic_stress of an inlet dialog (GW.7 PF-17)."""
    from .viscoelastic_stress_widget import valuesOf
    return valuesOf(dialog)


__all__ = __all__ + ['viscoelastic_stress_of']

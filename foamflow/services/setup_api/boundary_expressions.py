# -*- coding: utf-8 -*-
"""``setup_options().boundary_expressions`` -- executable boundary expressions (API_CONTRACTS §12.2).

Owner BC.  Ten ops (BCX-01..10):

=======  ===============  ====  =====================================================
BCX-01   targets          D     patch x field availability table (offer rule)
BCX-02   patch_symbols    D     SymbolTable(context='patch') (E10)
BCX-03   validate         P     ValidationReport (every pre-run refusal)
BCX-04   plan             P     generated codedFixedValue text + C++ body + symbol map
BCX-05   bind             T     write the generated text + binding record (sidecar)
BCX-06   get_binding      G     record + generated sha256 + staleness
BCX-07   list_bindings    G     every live binding
BCX-08   unbind           T     revert the field to standard, drop the record
BCX-09   compile_check    A     Job[CompileReport] -- wmake on a scratch copy
BCX-10   evaluate_patch   A     Job[PatchValues]   -- one step on a scratch copy
=======  ===============  ====  =====================================================

Planning is :mod:`foamflow.openfoam.boundary_conditions.boundary_expression_binding`
(shared with the GUI editor); compile/evaluate is
:mod:`foamflow.openfoam.boundary_conditions.boundary_expression_runtime`.
The sidecar (``custom_boundary_conditions.json``) is written through
``_tx.write_json_atomic`` inside a transaction with a compensating restore
(§2.4); the generation store cache is reset after commit.
"""
from __future__ import annotations

import asyncio
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Optional

from foamflow.services.results_api import _ops
from foamflow.services.results_api._base import SubAPI
from foamflow.services.results_api._jobs import Job, start_job
from foamflow.services.results_api._tx import transaction, write_json_atomic
from foamflow.services.results_api.errors import (CompileError, CycleError, DependencyError, DimensionError,
                                                  ExpressionSyntaxErr, ExpressionTypeErr, InactiveFieldError,
                                                  NotFoundError, RuntimeExecutionError, UnsupportedError,
                                                  ValidationError)
from foamflow.services.results_api.types import ValidationReport, _ApiValue

#: refusal code -> typed API error (W4-BC-03 refusal classes)
ERROR_CLASSES = {
    'expression_syntax': 'ExpressionSyntaxErr', 'missing_symbol': 'ValidationError', 'type': 'ExpressionTypeErr',
    'wrong_field_type': 'ExpressionTypeErr', 'dimensions': 'DimensionError', 'cycle': 'CycleError',
    'dependency': 'DependencyError', 'inactive_field': 'InactiveFieldError', 'patch_type': 'UnsupportedError',
    'missing_patch': 'NotFoundError', 'binding_source': 'ValidationError', 'inline_size': 'ValidationError',
}


# --------------------------------------------------------------------------- #
# Values
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class BoundaryBinding(_ApiValue):
    """What to bind: exactly one of ``text`` / ``expression_id`` / ``function_call``."""
    bcid: int
    field: str
    text: Optional[str] = None
    expression_id: Optional[str] = None
    function_call: Optional[str] = None
    declared_dims: Optional[str] = None


@dataclass(frozen=True)
class BindingTarget(_ApiValue):
    bcid: int
    region: str
    patch: str
    boundary_type: str
    mesh_type: str
    field: str
    field_class: Optional[str]
    dims: Optional[str]
    offered: bool
    reason: str
    binding_types: tuple = ('codedFixedValue',)
    bound: bool = False


@dataclass(frozen=True)
class BoundaryPlan(_ApiValue):
    bcid: int
    field: str
    patch: str
    text: str
    cpp_body: str
    cpp_expression: str
    symbol_map: dict
    name: str
    generated_sha256: str
    result_type: str
    dims: str
    record: dict


@dataclass(frozen=True)
class BindingRecord(_ApiValue):
    bcid: int
    field: str
    patch: str
    region: str
    record: dict
    generated_sha256: str
    text: str
    stale: bool = False
    stale_reason: str = ''


@dataclass(frozen=True)
class CompileReport(_ApiValue):
    bcid: int
    field: str
    ok: bool
    exit_code: int
    command: tuple
    log_tail: str
    compiler_errors: tuple
    scratch: str
    checked_sha256: str


@dataclass(frozen=True)
class PatchValues(_ApiValue):
    bcid: int
    field: str
    patch: str
    result_type: str
    dims: str
    times: tuple
    values: dict = dc_field(default_factory=dict)        # time name -> list (N or N x 3)
    face_centres: tuple = ()                             # independent polyMesh face centres (N x 3)
    face_areas: tuple = ()                               # independent face area vectors (N x 3)
    scratch: str = ''


# --------------------------------------------------------------------------- #
# Helpers (private)
# --------------------------------------------------------------------------- #
def _binding_mod():
    from foamflow.openfoam.boundary_conditions import boundary_expression_binding
    return boundary_expression_binding


def _runtime_mod():
    from foamflow.openfoam.boundary_conditions import boundary_expression_runtime
    return boundary_expression_runtime


def _model(case_root):
    from foamflow.openfoam.boundary_conditions.custom_bc_model import CustomBCModel
    _binding_mod().ensure_sync_listener()
    return CustomBCModel(Path(case_root), include_library=True)


def _sync(case_root):
    """The rename/edit hook, run before a read (a dependency changed outside a hooked commit)."""
    try:
        return _binding_mod().sync_case_bindings(case_root)
    except Exception:  # noqa: BLE001 -- a read must still report the (stale) binding
        return []


def _resolver(region: str):
    try:
        from foamflow.base.expressions.validation import make_field_resolver
        return make_field_resolver(region)
    except Exception:  # noqa: BLE001 -- no case model: header dims only
        return None


def _raise_for(errors: list, message: str = ''):
    """Raise the typed API error for the first refusal."""
    first = errors[0]
    code, msg = first['code'], message or first['message']
    if code == 'patch_type':
        raise UnsupportedError(msg, reason='patch_type', errors=errors)
    if code == 'missing_patch':
        raise NotFoundError(msg, code='missing_patch', errors=errors)
    if code == 'cycle':
        raise CycleError(msg, cycle=first.get('cycle', ()), errors=errors)
    if code == 'dependency':
        raise DependencyError(msg, missing=first.get('missing', ()), errors=errors)
    cls = {'expression_syntax': ExpressionSyntaxErr, 'type': ExpressionTypeErr,
           'wrong_field_type': ExpressionTypeErr, 'dimensions': DimensionError,
           'inactive_field': InactiveFieldError}.get(code, ValidationError)
    raise cls(msg, errors=errors, code=code)


def _spec(binding: BoundaryBinding):
    return _binding_mod().BindingSpec(text=binding.text, expression_id=binding.expression_id,
                                      function_call=binding.function_call, declared_dims=binding.declared_dims)


def _store_path(case_root) -> Path:
    from foamflow.openfoam.boundary_conditions.custom_bc_model import CustomBCModel
    return Path(case_root) / CustomBCModel.STORE_FILENAME


def _reset_generation_store():
    from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
    BoundaryCondition.reset_custom_bc_store()


def _record_value(bcid, field, rec: dict, text: str, stale: bool = False, why: str = '') -> BindingRecord:
    return BindingRecord(bcid=int(bcid), field=field, patch=rec.get('patch', ''), region=rec.get('region', ''),
                         record=dict(rec), generated_sha256=rec.get('generated_sha256', ''), text=text,
                         stale=stale, stale_reason=why)


class BoundaryExpressionsAPI(SubAPI):
    """``setup_options().boundary_expressions`` (BCX-01..10)."""

    FACADE = _ops.SETUP
    NAME = 'boundary_expressions'

    # ------------------------------------------------------------------ private
    def _target(self, bcid, field: str, resolver=None):
        ctx = self._require_case()
        try:
            return _binding_mod().resolve_target(bcid, field, case_root=ctx.case_root,
                                                 resolver=resolver if resolver is not None else None)
        except LookupError as e:
            raise NotFoundError(str(e), code='missing_patch', bcid=bcid) from e

    def _plan(self, binding: BoundaryBinding):
        """``(plan, target)``; refusals are in ``plan.errors`` (never raises on content)."""
        ctx = self._require_case()
        plan = _binding_mod().plan_for(binding.bcid, binding.field, _spec(binding), case_root=ctx.case_root)
        return plan, plan.target

    def _region_of(self, bcid) -> str:
        try:
            from foamflow.coredb.boundary_db import BoundaryDB
            name = BoundaryDB.getBoundaryName(bcid)
            region = BoundaryDB.getBoundaryRegion(bcid)
        except Exception as e:  # noqa: BLE001
            raise NotFoundError(f'boundary {bcid} does not exist', code='missing_patch', bcid=bcid) from e
        if not name:
            raise NotFoundError(f'boundary {bcid} does not exist', code='missing_patch', bcid=bcid)
        return region or ''

    def _patch_name(self, bcid) -> str:
        from foamflow.coredb.boundary_db import BoundaryDB
        self._region_of(bcid)
        return BoundaryDB.getBoundaryName(bcid)

    def _replan_record(self, bcid, field: str, rec: dict):
        return _binding_mod().replan_record(bcid, field, rec, case_root=self._require_case().case_root)

    def _bound_entry(self, bcid, field: str):
        """``(model, record, text)`` of a live binding; NotFoundError otherwise."""
        ctx = self._require_case()
        model = _model(ctx.case_root)
        rec = model.expression_binding(bcid, field)
        if rec is None:
            raise NotFoundError(f'no expression binding for field {field!r} on boundary {bcid}',
                                code='not_bound', bcid=bcid, field=field)
        return model, rec, model.effective_field_bcs(bcid).get(field, '')

    def _persist(self, model, mutate, op_id: str):
        ctx = self._require_case()
        with transaction() as tx:
            snap = model.snapshot()
            tx.compensate(lambda: model.restore(snap))
            mutate(model)
            write_json_atomic(_store_path(ctx.case_root), model.to_json())
            tx.after_commit(_reset_generation_store)

    # ------------------------------------------------------------------ BCX-01
    def targets(self, region: str = '') -> list:
        """Per patch x bindable field: offered?, why not, field class/dims, bound?"""
        ctx = self._require_case()
        from foamflow.coredb import coredb
        b = _binding_mod()
        from foamflow.base.expressions.patch_context import binding_offer
        try:
            boundaries = coredb.CoreDB().getBoundaryConditions(region)
        except Exception as e:  # noqa: BLE001
            raise NotFoundError(f'region {region!r} does not exist', code='missing_region') from e
        resolver = _resolver(region)
        fields = self._candidate_fields(ctx.case_root, region, resolver)
        model = _model(ctx.case_root)
        out = []
        for bcid, name, _ptype in boundaries:
            for f in fields:
                t = b.resolve_target(bcid, f, case_root=ctx.case_root, resolver=resolver)
                if t.ftype is None:
                    continue
                offered, reason = binding_offer(t.boundary_type, t.mesh_type, f)
                out.append(BindingTarget(bcid=int(bcid), region=region, patch=name, boundary_type=t.boundary_type,
                                         mesh_type=t.mesh_type, field=f, field_class=t.field_class,
                                         dims=str(t.dims) if t.dims is not None else None, offered=offered,
                                         reason=reason,
                                         bound=model.expression_binding(bcid, f) is not None))
        return out

    @staticmethod
    def _candidate_fields(case_root, region: str, resolver) -> list:
        names = set()
        tdir = Path(case_root, '0', region) if region else Path(case_root, '0')
        if tdir.is_dir():
            names |= {p.name for p in tdir.iterdir() if p.is_file() and not p.name.startswith('.')}
        names |= set(getattr(resolver, 'active_names', ()) or ())
        return sorted(names)

    # ------------------------------------------------------------------ BCX-02
    def patch_symbols(self, region: str, patch: str, field: str):
        """The patch-context SymbolTable for ``field`` on ``patch`` (E10)."""
        self._require_case()
        from foamflow.coredb import coredb
        bcs = {name: bcid for bcid, name, _t in coredb.CoreDB().getBoundaryConditions(region)}
        if patch not in bcs:
            raise NotFoundError(f'patch {patch!r} does not exist in region {region!r}', code='missing_patch')
        target = self._target(bcs[patch], field, _resolver(region))
        if target.ftype is None:
            raise ExpressionTypeErr(f"'{field}' is not a volScalarField/volVectorField of this case",
                                    code='wrong_field_type')
        return _binding_mod().build_table(target, resolver=_resolver(region))

    # ------------------------------------------------------------------ BCX-03
    def validate(self, binding: BoundaryBinding) -> ValidationReport:
        plan, target = self._plan(binding)
        extra = {}
        if plan.ok:
            extra = {'result_type': plan.record['result_type'], 'dims': plan.record['dims'],
                     'patch': target.patch, 'fields': plan.record['fields'],
                     'patch_symbols': plan.record['patch_symbols'], 'generated_sha256': plan.code.sha256}
        errors = tuple(dict(e, error_class=ERROR_CLASSES.get(e['code'], 'ValidationError')) for e in plan.errors)
        return ValidationReport(ok=plan.ok, errors=errors, extra=extra)

    # ------------------------------------------------------------------ BCX-04
    def plan(self, binding: BoundaryBinding) -> BoundaryPlan:
        plan, target = self._plan(binding)
        if not plan.ok:
            _raise_for(plan.errors)
        from foamflow.base.expressions.patch_context import PATCH_SYMBOLS
        from foamflow.base.expressions.symbols import cpp_safe_lookup
        symbol_map = {s: PATCH_SYMBOLS[s].cpp_local for s in plan.validation.patch_symbols}
        symbol_map.update({f: cpp_safe_lookup(f) for f in plan.validation.fields})
        return BoundaryPlan(bcid=int(binding.bcid), field=binding.field, patch=target.patch, text=plan.code.text,
                            cpp_body=plan.code.body, cpp_expression=plan.code.cpp_expression,
                            symbol_map=symbol_map, name=plan.code.name, generated_sha256=plan.code.sha256,
                            result_type=plan.record['result_type'], dims=plan.record['dims'],
                            record=dict(plan.record))

    # ------------------------------------------------------------------ BCX-05
    def bind(self, bcid, field: str, binding: BoundaryBinding) -> BindingRecord:
        ctx = self._guard_mutation('BCX-05')
        if int(binding.bcid) != int(bcid) or binding.field != field:
            raise ValidationError('binding.bcid/field disagree with the bind target',
                                  errors=[{'path': 'binding', 'code': 'target_mismatch',
                                           'message': f'binding is for {binding.bcid}/{binding.field}'}])
        plan, _target = self._plan(binding)
        if not plan.ok:
            _raise_for(plan.errors)
        model = _model(ctx.case_root)
        self._persist(model, lambda m: m.set_expression_binding(bcid, field, plan.code.text, plan.record),
                      'BCX-05')
        return _record_value(bcid, field, model.expression_binding(bcid, field), plan.code.text)

    # ------------------------------------------------------------------ BCX-06
    def get_binding(self, bcid, field: str) -> BindingRecord:
        _sync(self._require_case().case_root)
        _model_, rec, text = self._bound_entry(bcid, field)
        plan = self._replan_record(bcid, field, rec)
        stale, why = _binding_mod().is_stale(rec, plan)
        return _record_value(bcid, field, rec, text, stale, why)

    # ------------------------------------------------------------------ BCX-07
    def list_bindings(self) -> list:
        ctx = self._require_case()
        _sync(ctx.case_root)
        model = _model(ctx.case_root)
        out = []
        for bcid, field, rec in model.expression_bindings():
            plan = self._replan_record(bcid, field, rec)
            stale, why = _binding_mod().is_stale(rec, plan)
            out.append(_record_value(bcid, field, rec, model.effective_field_bcs(bcid).get(field, ''), stale, why))
        return out

    # ------------------------------------------------------------------ BCX-08
    def unbind(self, bcid, field: str) -> BindingRecord:
        self._guard_mutation('BCX-08')
        model, rec, text = self._bound_entry(bcid, field)
        self._persist(model, lambda m: m.remove_expression_binding(bcid, field), 'BCX-08')
        return _record_value(bcid, field, rec, text)

    # ------------------------------------------------------------------ BCX-09
    def compile_check(self, bcid, field: str, *, runner=None, scratch=None, text=None) -> Job:
        """Compile the field's codedFixedValue on a scratch copy (W4-BC-03).

        Works for a binding and for any hand-written coded custom text on the
        field.  Failure: the Job raises ``CompileError`` (compiler lines in
        ``details['compiler_errors']``); a binding is flagged
        ``compile_ok=False`` and stays saved, so the user corrects and re-runs.
        ``text`` compiles that entry instead of the saved one (the editor's
        unsaved content); the saved binding is flagged only when it is that text.
        """
        ctx = self._guard_job('BCX-09', post_process=True)
        region = self._region_of(bcid)
        model = _model(ctx.case_root)
        if text is None:
            text = model.effective_field_bcs(bcid).get(field)
        if not text:
            raise NotFoundError(f'field {field!r} on boundary {bcid} has no custom text to compile',
                                code='not_custom', bcid=bcid, field=field)
        if 'codedFixedValue' not in text and 'coded' not in text:
            raise UnsupportedError(f'field {field!r} on boundary {bcid} is not a coded boundary condition',
                                   reason='not_coded')
        patch = self._patch_name(bcid)
        rt = _runtime_mod()
        sha = _binding_mod().sha256_text(text)
        work = Path(scratch) if scratch else Path(ctx.case_root).parent / f'.{Path(ctx.case_root).name}.bcx_scratch' \
            / f'compile_{bcid}_{field}'

        async def run(job: Job) -> CompileReport:
            procs = []
            job.on_cancel(lambda: [p.kill() for p in procs if p.poll() is None])
            out = await asyncio.to_thread(rt.compile_check, ctx.case_root, work, region=region, field=field,
                                          patch=patch, entry=text, runner=runner, on_process=procs.append)
            report = CompileReport(bcid=int(bcid), field=field, ok=out.ok, exit_code=out.exit_code,
                                   command=tuple(out.command), log_tail=out.log_tail,
                                   compiler_errors=tuple(out.compiler_errors), scratch=out.scratch,
                                   checked_sha256=sha)
            fresh = _model(ctx.case_root)
            live = fresh.expression_binding(bcid, field)
            if live is not None and live.get('generated_sha256') == sha:
                self._persist(fresh, lambda m: m.set_binding_status(bcid, field, compile_ok=out.ok,
                                                                    compile_checked_sha256=sha), 'BCX-09')
            if not out.ok:
                first = out.compiler_errors[0] if out.compiler_errors else 'see the log tail'
                raise CompileError(f'{field} on {patch}: the codedFixedValue failed to compile: {first}',
                                   compiler_log_tail=out.log_tail, exit_code=out.exit_code,
                                   log_tail=out.log_tail, command=' '.join(map(str, out.command)),
                                   compiler_errors=list(out.compiler_errors), report=report.to_json())
            return report

        return start_job('BCX-09', ctx, run, key=('boundary_expressions.compile', ctx.case_id, int(bcid), field))

    # ------------------------------------------------------------------ BCX-10
    def evaluate_patch(self, bcid, field: str, *, times=None, runner=None, scratch=None) -> Job:
        """Evaluate the bound field on the patch at ``times`` (one solver step per time, scratch copy)."""
        ctx = self._guard_job('BCX-10', post_process=True)
        model, rec, text = self._bound_entry(bcid, field)
        region = rec.get('region', '') or self._region_of(bcid)
        patch = rec.get('patch') or self._patch_name(bcid)
        vector = rec.get('result_type') == 'vector'
        rt = _runtime_mod()
        base = Path(scratch) if scratch else Path(ctx.case_root).parent / f'.{Path(ctx.case_root).name}.bcx_scratch'
        wanted = [None] if not times else [float(t) for t in times]

        async def run(job: Job) -> PatchValues:
            procs = []
            job.on_cancel(lambda: [p.kill() for p in procs if p.poll() is None])
            values, names, polymesh = {}, [], None
            for i, t in enumerate(wanted):
                res = await asyncio.to_thread(rt.evaluate_patch, ctx.case_root, base / f'eval_{bcid}_{field}_{i}',
                                              region=region, field=field, patch=patch, entry=text, vector=vector,
                                              runner=runner, at_time=t, on_process=procs.append)
                out = res['outcome']
                if not out.ok:
                    if out.compiler_errors:
                        raise CompileError(f'{field} on {patch}: {out.compiler_errors[0]}',
                                           compiler_log_tail=out.log_tail, exit_code=out.exit_code,
                                           log_tail=out.log_tail, command=' '.join(map(str, out.command)))
                    raise RuntimeExecutionError(f'evaluating {field} on {patch} failed', exit_code=out.exit_code,
                                                log_tail=out.log_tail, command=' '.join(map(str, out.command)))
                values[res['time_name']] = res['values'].tolist()
                names.append(res['time'])
                polymesh = res['polymesh']
                job.set_progress((i + 1) / len(wanted))
            cf, sf = rt.poly_patch_geometry(polymesh, patch)
            return PatchValues(bcid=int(bcid), field=field, patch=patch, result_type=rec.get('result_type', ''),
                               dims=rec.get('dims', ''), times=tuple(names), values=values,
                               face_centres=tuple(map(tuple, cf.tolist())),
                               face_areas=tuple(map(tuple, sf.tolist())), scratch=str(base))

        return start_job('BCX-10', ctx, run, times=None,
                         key=('boundary_expressions.evaluate', ctx.case_id, int(bcid), field))


SUBAPI = BoundaryExpressionsAPI

__all__ = ['BoundaryExpressionsAPI', 'SUBAPI', 'BoundaryBinding', 'BindingTarget', 'BoundaryPlan', 'BindingRecord',
           'CompileReport', 'PatchValues', 'ERROR_CLASSES']


# --------------------------------------------------------------------------- FF-0271
def symbol_table_data(table) -> dict:
    """A SymbolTable (BCX-02's in-process result) as plain data, in the entry shape
    results.expressions.symbols gives: the operation setup.boundary_expressions.patch_symbols
    answers this (the method itself keeps the table for in-process callers)."""
    entries = []
    for name in table.names():
        sym = table.lookup(name)
        if sym is None or sym.kind == 'function':
            continue
        entries.append({'name': sym.name, 'kind': sym.kind,
                        'type': None if sym.ftype is None else sym.ftype.name.lower(),
                        'dims': None if sym.dims is None else str(sym.dims), 'region': sym.region,
                        'active': sym.active, 'source': sym.source,
                        'id': None if sym.id is None else str(sym.id), 'field_name': sym.field_name})
    return {'region': table.region, 'context': table.context, 'time': table.time, 'entries': entries,
            'functions': [f.signature() for f in table.functions.values()],
            'errors': {k: str(v) for k, v in table.errors.items()},
            'collisions': [list(c) for c in table.collisions]}

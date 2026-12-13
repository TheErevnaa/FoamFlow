# -*- coding: utf-8 -*-
"""The Results and Setup options API (``foamflow.services.results_api`` and
``foamflow.services.setup_api``) as operations.

One operation per public method of the frozen op table
(``results_api._ops.OP_TABLE``): ``results.<sub-API>.<method>`` and
``setup.<sub-API>.<method>``. A contract op served by two methods
(CTX-01 bind/rebind, MED-10 recipes/recipe, EXP-17 functions/function) gives
two operations with the same ``contract`` id, so the contract ids registered
equal ``FROZEN_OP_TOTAL``.

Each operation binds the API to the case open now and calls the method with
the parameters as keyword arguments: the result is the direct call's result,
in its JSON form. The layer keeps its own guards (case, busy, solver) and its
own transactions, so the operations are registered with
``transaction='layer'``, ``needs_case=False`` and
``refused_while_solver_runs=False``: the session adds nothing the direct call
would not do, except ``confirm`` on the removing methods.

Parameter and result schemas come from the method annotations (read from
source); a method without plain annotations is registered with an open
schema.
"""
from __future__ import annotations

from ..operations import Operation
from . import _introspect as I

# Method name -> what it does. 'query' reads; 'edit' changes the project's
# store; 'output' writes files or images outside the store (export, render).
QUERY = frozenset({
    'kinds', 'list', 'get', 'validate', 'plan', 'references', 'bind', 'rebind', 'snapshot', 'times',
    'resolve_time', 'regions', 'fields', 'patches', 'cell_zones', 'clouds', 'selection', 'refresh',
    'condition_sources', 'evaluate', 'describe', 'formats', 'validate_screenshot', 'validate_video',
    'recipes', 'recipe', 'decode', 'grammar', 'symbols', 'dependency_graph', 'functions', 'function',
    'series_options', 'value_range', 'particle_frames', 'inspect_effect', 'probe', 'read_series',
    'build_data', 'transform', 'targets', 'patch_symbols', 'get_binding', 'list_bindings', 'compile_check',
    'evaluate_patch', 'offered_boundary_types', 'view_factor_patch_types', 'sample', 'snap_point',
    'construct_plane', 'plan_function_object',
})
OUTPUT = frozenset({
    'compute', 'export', 'export_cells', 'export_quantities', 'report', 'render', 'screenshot',
    'record_video', 'export_data', 'export_image', 'materialize',
})
DESTRUCTIVE = frozenset({'remove', 'remove_display_item', 'remove_function', 'unbind'})
# (sub-API, method) whose class differs from the name's usual one
OVERRIDES = {('boundary_expressions', 'bind'): 'edit'}

# FF-0271: (sub-API, method) -> 'module:function' turning an in-process result into plain data
RESULT_DATA = {('boundary_expressions', 'patch_symbols'):
               'foamflow.services.setup_api.boundary_expressions:symbol_table_data'}

PREFIX = {'results': 'results', 'setup': 'setup'}
RECORD_MODULES = ('foamflow.services.results_api.types', 'foamflow.services.setup_api.fields')


def verb_class(method: str, sub: str = '') -> str:
    if (sub, method) in OVERRIDES:
        return OVERRIDES[(sub, method)]
    if method in QUERY:
        return 'query'
    if method in OUTPUT:
        return 'output'
    return 'edit'


def _api(facade: str):
    if facade == 'setup':
        from foamflow.services.setup_api import setup_options
        return setup_options()
    from foamflow.services.results_api import results
    return results()


def _as_data(sub: str, method: str, value):
    target = RESULT_DATA.get((sub, method))
    if target is None:
        return value
    import importlib
    module, name = target.split(':')
    return getattr(importlib.import_module(module), name)(value)


def _caller(facade: str, sub: str, method: str):
    def call(**kwargs):
        try:
            return _as_data(sub, method, getattr(getattr(_api(facade), sub), method)(**kwargs))
        except RuntimeError as exc:
            # A method that starts a Results job needs an event loop; without one
            # asyncio raises RuntimeError: answer with the session's own refusal.
            from ..session import _loop
            if _loop() is None:
                from ..errors import PreconditionFailed
                raise PreconditionFailed(f'{facade}.{sub}.{method} needs an event loop (a job runs on it)',
                                         reason='no_event_loop') from exc
            raise
    call.__name__ = f'{facade}_{sub}_{method}'
    return call


def operations() -> list:
    """Every operation of the op table, in table order."""
    from foamflow.services.results_api import _ops
    records = I.dataclass_names(RECORD_MODULES + tuple(spec['module'] for subs in _ops.OP_TABLE.values()
                                                       for spec in subs.values()))
    out = []
    for facade, subs in _ops.OP_TABLE.items():
        for sub, spec in subs.items():
            module = spec['module']
            cls_name = I.bound_name(module, 'SUBAPI')
            cls = I.class_def(module, cls_name) if cls_name else None
            if cls is None:
                raise ValueError(f'{module}: no SUBAPI class')
            found = I.members(cls)
            methods = {m: contract for contract, names in spec['ops'].items() for m in names}
            for method, contract in methods.items():
                if method not in found:
                    raise ValueError(f'{module}.{cls_name} has no method {method} ({contract})')
                _kind, fn = found[method]
                params, var_kwargs, reasons = I.params_of(fn)
                result, result_open = I.result_of(fn, records)
                if result_open:
                    reasons.append(f'result {result}')
                verb = verb_class(method, sub)
                op_id = f'{PREFIX[facade]}.{sub}.{method}'
                destructive = method in DESTRUCTIVE
                plan_op = f'{PREFIX[facade]}.{sub}.references' if (destructive and 'references' in found
                                                                     and 'references' in methods) else ''
                out.append(Operation(
                    id=op_id, family=PREFIX[facade], fn=_caller(facade, sub, method), params=params,
                    result=result, result_open=result_open,
                    errors=('validation_failed', 'not_found', 'conflict', 'precondition_failed',
                            'not_applicable', 'no_case', 'busy', 'persistence_failed', 'cancelled',
                            'execution_failed', 'internal_error'),
                    description=f'{verb}: {contract} ({spec["owner"]})',
                    reads=True, writes=verb == 'edit', destructive=destructive, needs_case=False,
                    refused_while_solver_runs=False, long_running=result == 'job', transaction='layer',
                    plan_op=plan_op, var_kwargs=var_kwargs, source=f'{module}.{cls_name}.{method} [{contract}]',
                    open_reasons=tuple(reasons)))
    return out


def contract_id(op: Operation) -> str:
    return op.source.rsplit('[', 1)[1].rstrip(']')


__all__ = ['operations', 'verb_class', 'contract_id', 'QUERY', 'OUTPUT', 'DESTRUCTIVE']


# APP_FAULTS G-S6 (step 4 S5 phase 2): a real sentence for each operation (results_descriptions.py) in place
# of the contract code alone ('query: SCF-05 (SCF)'); the contract id stays in ``source``. Appended so no
# register-cited line moves.
import dataclasses as _dataclasses  # noqa: E402

_operations_before_descriptions = operations


def _operations_described() -> list:
    from .results_descriptions import DESCRIPTIONS
    out = []
    for op in _operations_before_descriptions():
        sentence = DESCRIPTIONS.get(op.id)
        if sentence:
            verb = op.description.split(':', 1)[0]
            op = _dataclasses.replace(op, description=f'{verb}: {sentence}')
        out.append(op)
    return out


_operations_described.__wrapped__ = _operations_before_descriptions
operations = _operations_described


# Step 4 S4 phase 2 (the S5 leftover): results.plots.import_curve only reads the curve file
# (PLT-17: its job answers points or x/y data; nothing is stored or written), so its class is
# query, not edit (writes=False). Appended so no register-cited line moves.
OVERRIDES[('plots', 'import_curve')] = 'query'


# T6-B (2026-11-21): a parameter the source does not describe takes its sentence from
# results_descriptions.PARAM_DESCRIPTIONS (SHP2, API_CONVENTIONS.md 10); a docstring sentence or a
# schema description stays first. Appended so no register-cited line moves.
_operations_before_param_descriptions = operations


def _operations_with_param_descriptions() -> list:
    from .results_descriptions import param_description
    out = []
    for op in _operations_before_param_descriptions():
        params = tuple(p if (p.description or '').strip() else
                       _dataclasses.replace(p, description=param_description(op.id, p.name)) for p in op.params)
        out.append(_dataclasses.replace(op, params=params))
    return out


_operations_with_param_descriptions.__wrapped__ = _operations_before_param_descriptions
operations = _operations_with_param_descriptions

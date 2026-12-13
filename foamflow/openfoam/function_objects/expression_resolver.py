# -*- coding: utf-8 -*-
from __future__ import annotations

import re; from foamflow.openfoam.generation_report import writer_fault
from uuid import UUID

from foamflow.base.expression.expression import ExpressionConfiguration, ExpressionManager
from foamflow.coredb.general_db import GeneralDB
from foamflow_core.natural_name_uuid import uuidToNnstr


def expression_function_name(expression: ExpressionConfiguration) -> str:
    return f'expr_{uuidToNnstr(expression.uuid)}'


def expression_field_name(expression: ExpressionConfiguration) -> str:
    name = expression.fieldName.strip() or expression.name.strip()
    name = re.sub(r'[^A-Za-z0-9_]', '_', name)
    name = re.sub(r'_+', '_', name).strip('_')
    return name or f'exprField_{uuidToNnstr(expression.uuid)}'


def _timing_entries(region: str, interval: int | None, report: bool):
    if report:
        if GeneralDB.isTimeTransient():
            data = {
                'executeControl': 'writeTime',
                'executeInterval': 1,
                'writeControl': 'writeTime',
                'writeInterval': 1,
            }
        else:
            data = {
                'executeControl': 'onEnd',
                'writeControl': 'onEnd',
            }
    elif GeneralDB.isTimeTransient():
        data = {
            'executeControl': 'timeStep',
            'executeInterval': interval or 1,
            'writeControl': 'timeStep',
            'writeInterval': interval or 1,
        }
    else:
        data = {
            'executeControl': 'timeStep',
            'writeControl': 'onEnd',
        }

    if region:
        data['region'] = region
    return data


def build_expression_function_object(
        expression: ExpressionConfiguration,
        fallback_region: str = '',
        interval: int | None = None,
        report: bool = False) -> dict:
    if not expression.name.strip():
        raise ValueError('Expression name is required.')
    if not expression.expressionText.strip():
        raise ValueError(f'Expression "{expression.name}" is empty.')
    if not expression.dimensions.strip():
        raise ValueError(f'Expression "{expression.name}" dimensions are required.')

    region = expression.region or fallback_region

    from foamflow.openfoam.backend_capabilities import get_capabilities
    from foamflow.openfoam.function_objects.expression_codegen import generate_coded_fo
    from foamflow.coredb.configurations import ConfigurationException
    
    caps = get_capabilities()
    # FA-RG4-7: OpenFOAM 13 has no exprField function object; the coded
    # function object is the only expression mechanism.
    if caps.supports_codedFunctionObject:
        return generate_coded_fo(expression, region, interval, report)
    else:
        raise ConfigurationException("backend supports no expression mechanism")


def expressions_by_uuid(expression_refs: list[str]) -> list[ExpressionConfiguration]:
    wanted = set()
    for ref in expression_refs:
        if not str(ref).strip():
            continue
        try:
            wanted.add(str(UUID(str(ref))))
        except ValueError:
            continue
    return [
        expression for expression in ExpressionManager.getExpressions()
        if str(expression.uuid) in wanted
    ]


def build_expression_function_objects(
        expression_refs: list[str],
        fallback_region: str = '',
        interval: int | None = None,
        report: bool = False) -> tuple[dict[str, dict], list[str]]:
    """Function objects for ``expression_refs`` AND every saved expression they
    use transitively, producers first (EXPRESSION_CONTRACTS E3); the returned
    field names are those of the explicitly referenced expressions only.

    The order is a topological order of the dependency closure with ties
    broken by name then uuid, so it does not depend on storage order.
    A dependency cycle raises ``CycleError`` (E4).
    """
    from foamflow.base.expressions.symbols import build_dependency_graph
    explicit = expressions_by_uuid(expression_refs)
    saved = ExpressionManager.getExpressions()
    try:
        from foamflow.base.expression.expression import FunctionManager
        user_functions = FunctionManager.getFunctions()
    except Exception as exc:  # noqa: BLE001 -- no function store: no user functions
        writer_fault('expression_resolver.build_expression_function_objects', exc); user_functions = []
    graph = build_dependency_graph(saved, user_functions)
    by_id = {str(e.uuid): e for e in saved}
    functions = {}
    for nid in graph.topo_order([str(e.uuid) for e in explicit]):
        expression = by_id.get(nid)
        if expression is None:          # a user function: inlined, emits nothing
            continue
        functions[expression_function_name(expression)] = build_expression_function_object(
            expression, fallback_region, interval, report)
    fields = [expression_field_name(expression) for expression in explicit]
    return functions, fields


# --------------------------------------------------------------------------- #
# P-RMEX-27 (REP Phase F item 3): unknown expression refs are reported, not
# dropped.  ``expressions_by_uuid`` returns the stored expressions as before
# (a list, so every display caller keeps working) carrying ``unknown``: each
# non-blank ref that is not a uuid or names no stored expression, in input
# order.  ``build_expression_function_objects`` -- the builder every run path
# uses (controlDict monitors, EXP-13 plan, the report planner) -- raises
# UnknownExpressionRefs naming them instead of emitting a plan without the
# field the consumer was built for.
# --------------------------------------------------------------------------- #
from foamflow.coredb.configurations import ConfigurationException as _ConfigurationException  # noqa: E402


class UnknownExpressionRefs(_ConfigurationException):
    """Expression refs that name no stored expression; ``refs`` lists them."""

    def __init__(self, refs):
        self.refs = tuple(refs)
        super().__init__('No expression with id {} (deleted, or not an expression id)'.format(
            ', '.join(self.refs)))


class ResolvedExpressions(list):
    """The stored expressions a ref list names; ``unknown`` holds the refs that name none."""

    def __init__(self, found=(), unknown=()):
        super().__init__(found)
        self.unknown = tuple(unknown)


_expressions_by_uuid_dropping = expressions_by_uuid


def expressions_by_uuid(expression_refs: list[str]) -> ResolvedExpressions:  # noqa: F811
    found = _expressions_by_uuid_dropping(expression_refs)
    known = {str(expression.uuid) for expression in found}
    unknown = []
    for ref in expression_refs or ():
        text = str(ref).strip()
        if not text:
            continue
        try:
            key = str(UUID(text))
        except ValueError:
            unknown.append(text)
            continue
        if key not in known:
            unknown.append(text)
    return ResolvedExpressions(found, unknown)


_build_expression_function_objects_unchecked = build_expression_function_objects


def build_expression_function_objects(  # noqa: F811
        expression_refs: list[str],
        fallback_region: str = '',
        interval: int | None = None,
        report: bool = False) -> tuple[dict[str, dict], list[str]]:
    unknown = expressions_by_uuid(list(expression_refs or ())).unknown
    if unknown:
        raise UnknownExpressionRefs(unknown)
    return _build_expression_function_objects_unchecked(expression_refs, fallback_region, interval, report)


build_expression_function_objects.__doc__ = _build_expression_function_objects_unchecked.__doc__

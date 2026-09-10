# -*- coding: utf-8 -*-
from __future__ import annotations

import re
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


def _quote_expression(text: str) -> str:
    text = text.strip()
    if text.startswith('"') and text.endswith('"'):
        return text
    return f'"{text}"'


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
    if caps.supports_exprField:
        data = {
            'type': 'exprField',
            'field': expression_field_name(expression),
            'expression': _quote_expression(expression.expressionText),
            'dimensions': expression.dimensions,
            'autowrite': 'true',
            'writeToFile': 'false',
        }
        data.update(_timing_entries(region, interval, report))
        return data
    elif caps.supports_codedFunctionObject:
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
    functions = {}
    fields = []
    for expression in expressions_by_uuid(expression_refs):
        functions[expression_function_name(expression)] = build_expression_function_object(
            expression, fallback_region, interval, report)
        fields.append(expression_field_name(expression))
    return functions, fields

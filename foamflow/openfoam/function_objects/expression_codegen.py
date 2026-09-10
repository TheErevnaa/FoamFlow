# -*- coding: utf-8 -*-
from __future__ import annotations

import re
from PyFoam.Basics.DataStructures import Unparsed
from foamflow.coredb.configurations import ConfigurationException
from foamflow.base.expressions.ast_model import ASTNode, Num, FieldRef, Component, Call, BinOp, UnaryOp, FType
from foamflow.openfoam.function_objects.expression_resolver import (
    expression_function_name, expression_field_name, _timing_entries
)

def is_field_expr(node: ASTNode) -> bool:
    if isinstance(node, Num):
        return False
    elif isinstance(node, FieldRef):
        return node.name != 'pi'
    elif isinstance(node, Component):
        return True
    elif isinstance(node, UnaryOp):
        return is_field_expr(node.operand)
    elif isinstance(node, BinOp):
        return is_field_expr(node.left) or is_field_expr(node.right)
    elif isinstance(node, Call):
        return any(is_field_expr(arg) for arg in node.args)
    return False

def emit_cpp(node: ASTNode) -> str:
    if isinstance(node, Num):
        return str(node.value)
    
    elif isinstance(node, FieldRef):
        if node.name == 'pi':
            return "constant::mathematical::pi"
        return node.name
    
    elif isinstance(node, Component):
        axis_map = {'x': 'X', 'y': 'Y', 'z': 'Z'}
        return f"{emit_cpp(node.field)}.component(vector::{axis_map[node.axis]})"
    
    elif isinstance(node, BinOp):
        if node.op in ('+', '-'):
            left_is_field = is_field_expr(node.left)
            right_is_field = is_field_expr(node.right)
            if left_is_field and not right_is_field:
                return f"({emit_cpp(node.left)} {node.op} Foam::dimensionedScalar(\"num\", get_dims({emit_cpp(node.left)}), {emit_cpp(node.right)}))"
            elif right_is_field and not left_is_field:
                return f"(Foam::dimensionedScalar(\"num\", get_dims({emit_cpp(node.right)}), {emit_cpp(node.left)}) {node.op} {emit_cpp(node.right)})"
        return f"({emit_cpp(node.left)} {node.op} {emit_cpp(node.right)})"
    
    elif isinstance(node, UnaryOp):
        return f"({node.op}{emit_cpp(node.operand)})"
    
    elif isinstance(node, Call):
        args_str = ", ".join(emit_cpp(arg) for arg in node.args)
        return f"{node.fn}({args_str})"
    
    else:
        raise NotImplementedError(f"Unsupported AST node class in C++ emitter: {node.__class__}")

def generate_coded_fo(expression, region='', interval=None, report=False) -> dict:
    from foamflow.base.expressions.validation import make_field_resolver, validate
    from foamflow.base.expressions.parser import parse
    from foamflow.base.expressions.type_checker import check_type
    
    if not expression.name.strip():
        raise ConfigurationException("Expression name is required.")
    if not expression.expressionText.strip():
        raise ConfigurationException(f"Expression '{expression.name}' is empty.")
    if not expression.dimensions.strip():
        raise ConfigurationException(f"Expression '{expression.name}' dimensions are required.")
        
    region_name = region or getattr(expression, 'region', '')
    
    resolver = make_field_resolver(region_name)
    validation_res = validate(expression.expressionText, resolver, expression.dimensions)
    if not validation_res.ok:
        raise ConfigurationException(f"Expression validation failed: {validation_res.errors[0]}")
        
    ast_node = parse(expression.expressionText)
    cpp_expr = emit_cpp(ast_node)
    
    dim_match = re.match(r'^\s*\[\s*(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s*\]\s*$', expression.dimensions)
    if not dim_match:
        raise ConfigurationException(f"Invalid dimension string format: {expression.dimensions}")
    dims = [int(x) for x in dim_match.groups()]
    dims_cpp = f"dimensionSet({','.join(str(d) for d in dims)})"
    
    res_type = check_type(ast_node, resolver)
    if res_type == FType.SCALAR:
        result_class = 'volScalarField'
        dimensioned_class = 'dimensionedScalar'
        default_value = '0.0'
    elif res_type == FType.VECTOR:
        result_class = 'volVectorField'
        dimensioned_class = 'dimensionedVector'
        default_value = 'vector::zero'
    else:
        raise ConfigurationException(f"Unsupported expression result type: {res_type}")
        
    lookups = []
    unique_referenced = []
    for f in validation_res.referenced_fields:
        if f != 'pi' and f not in unique_referenced:
            unique_referenced.append(f)
            
    for f in unique_referenced:
        ft = resolver(f)
        if ft == FType.VECTOR:
            cpp_class = "volVectorField"
        else:
            cpp_class = "volScalarField"
        lookups.append(f'            const {cpp_class}& {f} = mesh.lookupObject<{cpp_class}>("{f}");')
    lookups_str = "\n".join(lookups)
    
    fo_name = expression_function_name(expression)
    field_name = expression_field_name(expression)
    
    local_code_cpp = f"""#{{
        template<class FieldType>
        static const Foam::dimensionSet& get_dims(const FieldType& f)
        {{
            return f.dimensions();
        }}
        template<class FieldType>
        static const Foam::dimensionSet& get_dims(const Foam::tmp<FieldType>& f)
        {{
            return f().dimensions();
        }}

        static void update_{fo_name}(const Foam::fvMesh& mesh)
        {{
            using namespace Foam;
{lookups_str}

            if (!mesh.foundObject<{result_class}>("{field_name}"))
            {{
                {result_class}* fldPtr = new {result_class}
                (
                    IOobject("{field_name}", mesh.time().name(), mesh,
                             IOobject::NO_READ, IOobject::AUTO_WRITE),
                    mesh,
                    {dimensioned_class}("{field_name}",
                        {dims_cpp}, {default_value})
                );
                fldPtr->store();
            }}
            {result_class}& result =
                mesh.lookupObjectRef<{result_class}>("{field_name}");
            result = {cpp_expr};
            result.correctBoundaryConditions();
        }}
    #}}"""
    
    code_execute_cpp = f"""#{{
        update_{fo_name}(mesh());
    #}}"""
    
    code_write_cpp = f"""#{{
        update_{fo_name}(mesh());   // refresh so the written field is never stale
        // NOTE: no explicit .write() - the field is store()d with AUTO_WRITE,
        // so the registry writes it at write time; an explicit write() here
        // would double-write. codeWrite exists solely to refresh before that.
    #}}"""
    
    fields_cpp_str = ", ".join(f'"{f}"' for f in unique_referenced)
    code_fields_cpp = f"""#{{
        return wordList({{{fields_cpp_str}}});
    #}}"""
    
    data = {
        'type': 'coded',
        "libs": ['libutilityFunctionObjects.so'],
        'name': fo_name,
        'codeFields': Unparsed(code_fields_cpp),
        'localCode': Unparsed(local_code_cpp),
        'codeExecute': Unparsed(code_execute_cpp),
        'codeWrite': Unparsed(code_write_cpp),
        '_generated_field': field_name
    }
    
    data.update(_timing_entries(region_name, interval, report))
    return data

def get_consumed_fields(fo_dict: dict) -> list[str]:
    consumed = []
    fields = fo_dict.get('fields')
    if fields:
        if isinstance(fields, list):
            consumed.extend(fields)
        elif isinstance(fields, str):
            consumed.append(fields)
    field = fo_dict.get('field')
    if field and isinstance(field, str):
        consumed.append(field)
    return consumed

def assert_expression_ordering(functions: dict):
    produced_fields = {}
    for fo_key, fo_dict in functions.items():
        gen_field = fo_dict.get('_generated_field') or (fo_dict.get('field') if fo_dict.get('type') == 'exprField' else None)
        if gen_field:
            produced_fields[gen_field] = fo_key
            
    seen_producers = set()
    for fo_key, fo_dict in functions.items():
        if fo_key in produced_fields.values():
            seen_producers.add(fo_key)
            
        consumed = get_consumed_fields(fo_dict)
        for field in consumed:
            if field in produced_fields:
                producer_key = produced_fields[field]
                if producer_key not in seen_producers:
                    raise ConfigurationException(
                        f"Ordering violation: Consumer function object '{fo_key}' executes "
                        f"before its required expression field producer '{producer_key}' "
                        f"(which generates field '{field}')."
                    )

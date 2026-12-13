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
            # fieldAverage lists `{name: {mean on; ...}}` entries or `(name, {..})` pairs (FA-RH2-5).
            for entry in fields:
                consumed.extend(entry if isinstance(entry, dict) else entry[:1] if isinstance(entry, (tuple, list)) else [entry])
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


# --------------------------------------------------------------------------- #
# W4 MON-EXPR (EXPRESSION_CONTRACTS E1/E2/E7/E11): end-of-file override.
#
# * C++ identifiers: every looked-up object is bound to a generated local
#   (`cpp_safe_lookup`), never to its raw name, so `alpha.water`, `mesh` or
#   `result` cannot break or shadow the generated code.
# * Saved expressions referenced by name resolve to the producer's output
#   field (the producer function object runs first, E3).
# * User functions are inlined (E1).
# * A constant next to a field in +/- carries the constant's INFERRED
#   dimensions (E7: `T - 273.15*K_`), and the legacy "take the field's
#   dimensions" wrapper is kept only where the field's dimensions are unknown.
# The originals stay as `_legacy_*` for the A2 parity test.
# --------------------------------------------------------------------------- #
_legacy_emit_cpp = emit_cpp
_legacy_generate_coded_fo = generate_coded_fo


def _is_constant(node: ASTNode) -> bool:
    from foamflow.base.expressions.dimensions import CONSTANT_NAMES
    if isinstance(node, Num):
        return True
    if isinstance(node, FieldRef):
        return node.name in CONSTANT_NAMES
    if isinstance(node, Component):
        return False
    if isinstance(node, UnaryOp):
        return _is_constant(node.operand)
    if isinstance(node, BinOp):
        return _is_constant(node.left) and _is_constant(node.right)
    if isinstance(node, Call):
        return all(_is_constant(a) for a in node.args)
    return False


def emit_cpp(node: ASTNode, idents: dict | None = None, dims_of=None) -> str:  # noqa: F811
    """C++ for ``node``.

    ``idents`` maps a referenced name to its C++ local; by default every name
    goes through ``cpp_safe_lookup``.  ``dims_of`` (name -> Dimensions|None)
    enables the E7 literal rule.
    """
    from foamflow.base.expressions.dimensions import UNIT_CONSTANTS, infer_dims
    from foamflow.base.expressions.symbols import cpp_safe_lookup

    def ident(name):
        if idents is not None and name in idents:
            return idents[name]
        return cpp_safe_lookup(name)

    def dims(n):
        if dims_of is None:
            return None
        try:
            return infer_dims(n, dims_of=dims_of)
        except Exception:  # noqa: BLE001 -- validation already ran; unknown here
            return None

    def emit(n):
        if isinstance(n, Num):
            return str(n.value)
        if isinstance(n, FieldRef):
            if n.name == 'pi':
                return "constant::mathematical::pi"
            if n.name in UNIT_CONSTANTS:
                return repr(float(UNIT_CONSTANTS[n.name][1]))
            return ident(n.name)
        if isinstance(n, Component):
            axis_map = {'x': 'X', 'y': 'Y', 'z': 'Z'}
            return f"{emit(n.field)}.component(vector::{axis_map[n.axis]})"
        if isinstance(n, BinOp):
            if n.op in ('+', '-'):
                lc, rc = _is_constant(n.left), _is_constant(n.right)
                if lc != rc:
                    const, fld = (n.left, n.right) if lc else (n.right, n.left)
                    fdims = dims(fld)
                    if fdims is not None:
                        from foamflow.base.expressions.dimensions import is_pure_number
                        cdims = None if is_pure_number(const) else dims(const)
                        wrapped = (f'Foam::dimensionedScalar("c", {(cdims if cdims is not None else fdims).cpp()}, '
                                   f'{emit(const)})')
                    else:
                        wrapped = f'Foam::dimensionedScalar("num", get_dims({emit(fld)}), {emit(const)})'
                    if lc:
                        return f"({wrapped} {n.op} {emit(fld)})"
                    return f"({emit(fld)} {n.op} {wrapped})"
            return f"({emit(n.left)} {n.op} {emit(n.right)})"
        if isinstance(n, UnaryOp):
            return f"({n.op}{emit(n.operand)})"
        if isinstance(n, Call):
            return f"{n.fn}({', '.join(emit(a) for a in n.args)})"
        raise NotImplementedError(f"Unsupported AST node class in C++ emitter: {n.__class__}")

    return emit(node)


def generate_coded_fo(expression, region='', interval=None, report=False) -> dict:  # noqa: F811
    from foamflow.base.expressions.validation import make_field_resolver, validate
    from foamflow.base.expressions.symbols import inline_calls, referenced_names, cpp_safe_lookup
    from foamflow.base.expressions.dimensions import CONSTANT_NAMES

    if not expression.name.strip():
        raise ConfigurationException("Expression name is required.")
    if not expression.expressionText.strip():
        raise ConfigurationException(f"Expression '{expression.name}' is empty.")
    if not expression.dimensions.strip():
        raise ConfigurationException(f"Expression '{expression.name}' dimensions are required.")

    region_name = region or getattr(expression, 'region', '')

    resolver = make_field_resolver(region_name)
    validation_res = validate(expression.expressionText, resolver, expression.dimensions,
                              expr_id=getattr(expression, 'uuid', None), name=expression.name,
                              region=region_name)
    if not validation_res.ok:
        raise ConfigurationException(f"Expression validation failed: {validation_res.errors[0]}")

    table = validation_res.symbol_table
    ast_node = inline_calls(validation_res.ast, table.functions)

    dim_match = re.match(r'^\s*\[\s*(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s+(-?\d+)\s*\]\s*$', expression.dimensions)
    if not dim_match:
        raise ConfigurationException(f"Invalid dimension string format: {expression.dimensions}")
    dims = [int(x) for x in dim_match.groups()]
    dims_cpp = f"dimensionSet({','.join(str(d) for d in dims)})"

    res_type = validation_res.result_type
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

    idents = {}
    objects = []
    lookups = []
    for name in referenced_names(ast_node):
        if name in CONSTANT_NAMES:
            continue
        sym = table.lookup(name)
        obj = sym.field_name if (sym is not None and sym.kind == 'expression' and sym.field_name) else name
        ft = sym.ftype if sym is not None else resolver(name)
        cpp_class = "volVectorField" if ft == FType.VECTOR else "volScalarField"
        local = cpp_safe_lookup(obj)
        idents[name] = local
        if obj not in objects:
            objects.append(obj)
            lookups.append(f'            const {cpp_class}& {local} = mesh.lookupObject<{cpp_class}>("{obj}");')
    lookups_str = "\n".join(lookups)

    cpp_expr = emit_cpp(ast_node, idents, dims_of=table.dims_of if table.dims_known else None)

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

    fields_cpp_str = ", ".join(f'"{f}"' for f in objects)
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


# --------------------------------------------------------------------------- P-RMEX-13
# A unit constant (K_, m_, s_, kg_, Pa_, mps_) carries dimensions in the validator
# (dimensions.UNIT_CONSTANTS) but the emitter above wrote it as a bare double, so the
# compiled field lost them: `p*s_*s_/(m_*m_)` checked as dimensionless and ran as
# [m2 s-2]; `T/(300*K_)` fed exp() a kelvin field.  v13 then aborted the run with
# "Different dimensions for =".  A unit constant is now a dimensionedScalar; inside
# the E7 additive wrapper (which supplies the constant's dimensions itself) a
# constant sub-tree is still emitted as its plain numeric value.
def emit_cpp(node: ASTNode, idents: dict | None = None, dims_of=None) -> str:  # noqa: F811
    """C++ for ``node`` (see the definition above; unit constants keep their dimensions)."""
    from foamflow.base.expressions.dimensions import UNIT_CONSTANTS, infer_dims
    from foamflow.base.expressions.symbols import cpp_safe_lookup

    def ident(name):
        if idents is not None and name in idents:
            return idents[name]
        return cpp_safe_lookup(name)

    def dims(n):
        if dims_of is None:
            return None
        try:
            return infer_dims(n, dims_of=dims_of)
        except Exception:  # noqa: BLE001 -- validation already ran; unknown here
            return None

    def unit(name, numeric):
        udims, value = UNIT_CONSTANTS[name]
        if numeric:
            return repr(float(value))
        return f'Foam::dimensionedScalar("{name}", {udims.cpp()}, {float(value)!r})'

    def emit(n, numeric=False):
        if isinstance(n, Num):
            # FA-RH2-1 / FA-RH2-2: always a C++ double literal.  An integer literal
            # makes `1/2` integer division (0) and leaves `min(field, 1)` with no
            # deducible Type (v13 GeometricFieldFunctions.H:271-272 BINARY_TYPE_FUNCTION).
            return repr(float(n.value))
        if isinstance(n, FieldRef):
            if n.name == 'pi':
                return "constant::mathematical::pi"
            if n.name in UNIT_CONSTANTS:
                return unit(n.name, numeric)
            return ident(n.name)
        if isinstance(n, Component):
            axis_map = {'x': 'X', 'y': 'Y', 'z': 'Z'}
            return f"{emit(n.field, numeric)}.component(vector::{axis_map[n.axis]})"
        if isinstance(n, BinOp):
            if n.op in ('+', '-') and not numeric:
                lc, rc = _is_constant(n.left), _is_constant(n.right)
                if lc != rc:
                    const, fld = (n.left, n.right) if lc else (n.right, n.left)
                    fdims = dims(fld)
                    if fdims is not None:
                        from foamflow.base.expressions.dimensions import is_pure_number
                        cdims = None if is_pure_number(const) else dims(const)
                        wrapped = (f'Foam::dimensionedScalar("c", {(cdims if cdims is not None else fdims).cpp()}, '
                                   f'{emit(const, True)})')
                    else:
                        wrapped = f'Foam::dimensionedScalar("num", get_dims({emit(fld)}), {emit(const, True)})'
                    if lc:
                        return f"({wrapped} {n.op} {emit(fld)})"
                    return f"({emit(fld)} {n.op} {wrapped})"
            return f"({emit(n.left, numeric)} {n.op} {emit(n.right, numeric)})"
        if isinstance(n, UnaryOp):
            return f"({n.op}{emit(n.operand, numeric)})"
        if isinstance(n, Call):
            return f"{n.fn}({', '.join(emit(a, numeric) for a in n.args)})"
        raise NotImplementedError(f"Unsupported AST node class in C++ emitter: {n.__class__}")

    return emit(node)

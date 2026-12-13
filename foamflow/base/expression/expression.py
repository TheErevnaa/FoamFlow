# -*- coding: utf-8 -*-
from __future__ import annotations

from dataclasses import dataclass
from uuid import UUID, uuid4

from foamflow.coredb.coredb import CoreDB, nsmap
from foamflow.coredb.libdb import E, xmlToStr


EXPRESSIONS_XPATH = '/expressions'
EXPRESSION_XPATH = '/expressions/expression'


def _expressionXPath(uuid):
    return f'{EXPRESSION_XPATH}[uuid="{uuid}"]'


@dataclass
class ExpressionConfiguration:
    uuid: UUID
    name: str
    expressionText: str
    dimensions: str = '[0 0 0 0 0 0 0]'
    fieldName: str = ''
    region: str = ''

    @classmethod
    def new(cls):
        uuid = uuid4()
        return ExpressionConfiguration(uuid, ExpressionManager.newName(), '0')

    @staticmethod
    def fromElement(e):
        return ExpressionConfiguration(
            uuid=UUID(e.find('uuid', namespaces=nsmap).text),
            name=e.find('name', namespaces=nsmap).text,
            expressionText=e.find('expressionText', namespaces=nsmap).text or '',
            dimensions=e.find('dimensions', namespaces=nsmap).text or '[0 0 0 0 0 0 0]',
            fieldName=e.find('fieldName', namespaces=nsmap).text or '',
            region=xmlToStr(e.find('region', namespaces=nsmap).text),
        )

    def toElement(self):
        return E('expression',
                 E('uuid', self.uuid),
                 E('name', self.name),
                 E('expressionText', self.expressionText),
                 E('dimensions', self.dimensions),
                 E('fieldName', self.fieldName),
                 E('region', self.region))


class ExpressionManager:
    @staticmethod
    def newName():
        i = 1
        name = 'expression-1'
        while ExpressionManager.isExistingName(name):
            i += 1
            name = f'expression-{i}'
        return name

    @staticmethod
    def ensureBranch():
        if not CoreDB().exists(EXPRESSIONS_XPATH):
            CoreDB().addElement('/configuration', E('expressions'))

    @staticmethod
    def isExistingName(name):
        return CoreDB().exists(f'expressions/expression[name="{name}"]')

    @staticmethod
    def getExpressions():
        if not CoreDB().exists(EXPRESSIONS_XPATH):
            return []
        return [ExpressionConfiguration.fromElement(e) for e in CoreDB().getElements(EXPRESSION_XPATH)]

    @staticmethod
    def addExpression(data: ExpressionConfiguration):
        # CoreDB writes must run inside a transaction (require_transaction).
        with CoreDB():
            ExpressionManager.ensureBranch()
            CoreDB().addElement(EXPRESSIONS_XPATH, data.toElement())

    @staticmethod
    def updateExpression(data: ExpressionConfiguration):
        with CoreDB():
            ExpressionManager.ensureBranch()
            CoreDB().replaceElement(_expressionXPath(data.uuid), data.toElement())

    @staticmethod
    def removeExpression(uuid):
        with CoreDB():
            if CoreDB().exists(EXPRESSIONS_XPATH):
                CoreDB().removeElement(_expressionXPath(uuid))


# --------------------------------------------------------------------------- #
# W4 MON-EXPR: user functions (EXPRESSION_CONTRACTS E1), name collisions (E5),
# rename/delete propagation (E6).  /expressions is `xs:any processContents=
# "skip"` at v63, so <function> elements are already schema-valid; v64 only
# documents them.
# --------------------------------------------------------------------------- #
FUNCTION_XPATH = '/expressions/function'


def _functionXPath(uuid):
    return f'{FUNCTION_XPATH}[uuid="{uuid}"]'


def _text(e, tag, default=''):
    child = e.find(tag, namespaces=nsmap)
    return default if child is None or child.text is None else child.text


def functionToElement(f):
    params = [E('param', E('name', p.name), E('type', p.type), E('dimensions', p.dims or ''))
              for p in f.params]
    return E('function',
             E('uuid', str(f.uuid)),
             E('name', f.name),
             *params,
             E('body', f.body),
             E('resultType', f.result_type),
             E('dimensions', f.result_dims or ''),
             E('description', f.description or ''))


def functionFromElement(e):
    from foamflow.base.expressions.symbols import FunctionDef, Param
    params = tuple(Param(_text(p, 'name'), _text(p, 'type', 'scalar'), _text(p, 'dimensions') or None)
                   for p in e.findall('param', namespaces=nsmap))
    return FunctionDef(UUID(_text(e, 'uuid')), _text(e, 'name'), params, _text(e, 'body'),
                       _text(e, 'resultType', 'scalar'), _text(e, 'dimensions') or None,
                       _text(e, 'description'))


# Consumers of a saved expression (EXP-10/11).  fn(expression) -> list of
# (owner_kind, owner_id, owner_name, slot).  PLOT/GFX/BC register their slots.
_EXPRESSION_REFERENCE_SLOTS: dict = {}


def register_reference_slot(owner_kind: str, fn):
    _EXPRESSION_REFERENCE_SLOTS[owner_kind] = fn


def _expression_text_consumers(expression):
    from foamflow.base.expressions.symbols import build_dependency_graph
    exprs = ExpressionManager.getExpressions()
    graph = build_dependency_graph(exprs, FunctionManager.getFunctions())
    by_id = {str(x.uuid): x for x in exprs}
    return [('expression', i, by_id[i].name, 'expressionText')
            for i in sorted(graph.dependants(expression.uuid))
            if i in by_id and str(expression.uuid) in graph.edges.get(i, ())]


def _monitor_consumers(expression):
    from foamflow.base.monitor.monitor import MonitorManager
    out = []
    for m in MonitorManager.getFunctionObjectMonitors():
        if str(expression.uuid) in [str(r) for r in m.expressionRefs]:
            out.append(('monitor', str(m.monitorBase.uuid), m.monitorBase.name, 'expressionRefs'))
    return out


def _report_consumers(expression):
    from foamflow.base.report.report import ReportManager
    out = []
    for r in ReportManager.getFunctionObjectReports():
        if str(expression.uuid) in [str(x) for x in r.expressionRefs]:
            out.append(('report', str(r.uuid), r.name, 'expressionRefs'))
    return out


register_reference_slot('expression', _expression_text_consumers)
register_reference_slot('monitor', _monitor_consumers)
register_reference_slot('report', _report_consumers)


def expressionReferences(uuid) -> list:
    """Every consumer of expression ``uuid`` across the registered slots."""
    expression = next((x for x in ExpressionManager.getExpressions() if str(x.uuid) == str(uuid)), None)
    if expression is None:
        return []
    out = []
    for fn in list(_EXPRESSION_REFERENCE_SLOTS.values()):
        out.extend(fn(expression))
    return out


def _symbolTable(region, exclude_ids=()):
    from foamflow.base.expressions.symbols import build_symbol_table
    return build_symbol_table(region or '', exclude_ids=exclude_ids)


def checkExpressionNames(data: ExpressionConfiguration):
    """E5: label and output field name must be free in the region namespace."""
    from foamflow.base.expressions.symbols import check_new_name
    from foamflow.base.expressions.errors import NameCollisionError
    from foamflow.openfoam.function_objects.expression_resolver import expression_field_name
    table = _symbolTable(data.region, exclude_ids=[data.uuid])
    check_new_name(data.name, table, kind='expression', own_id=data.uuid)
    out = expression_field_name(data)
    if out != data.name:
        owner = table.namespace_owner(out)
        if owner is not None and str(owner.id) != str(data.uuid):
            raise NameCollisionError(out, owner, f"output field '{out}' is already used"
                                                 + (f' by a {owner.kind}' if owner.kind else ''))
    for other in ExpressionManager.getExpressions():
        if str(other.uuid) != str(data.uuid) and (other.region or '') in ((data.region or ''), '') \
                and expression_field_name(other) == out:
            raise NameCollisionError(out, None, f"output field '{out}' is already produced by '{other.name}'")


def validateExpressionStrict(data: ExpressionConfiguration):
    """Full E2-E8 validation; raises the first typed error."""
    from foamflow.base.expressions.validation import make_field_resolver, validate
    from foamflow.base.expressions.errors import DependencyError
    res = validate(data.expressionText, make_field_resolver(data.region or ''), data.dimensions,
                   expr_id=data.uuid, name=data.name, region=data.region or '')
    if not res.ok:
        err = res.error_objects[0] if res.error_objects else None
        if isinstance(err, Exception):
            raise err
        raise DependencyError(res.errors[0] if res.errors else 'invalid expression')
    return res


def _revalidateDependants(changed_ids):
    """Every expression that (transitively) uses ``changed_ids`` must still validate."""
    from foamflow.base.expressions.symbols import build_dependency_graph
    from foamflow.base.expressions.errors import DependencyError
    exprs = ExpressionManager.getExpressions()
    graph = build_dependency_graph(exprs, FunctionManager.getFunctions())
    deps = set()
    for i in changed_ids:
        deps |= graph.dependants(i)
    bad = []
    for x in exprs:
        if str(x.uuid) in deps:
            try:
                validateInOwnContext(x)
            except Exception as e:  # noqa: BLE001 -- collected and refused together
                bad.append((x.name, str(e)))
    if bad:
        raise DependencyError('dependants would become invalid: '
                              + '; '.join(f'{n}: {m}' for n, m in bad), [n for n, _ in bad])


def createExpressionChecked(data: ExpressionConfiguration):
    """EXP-06: refuse collisions (E5), cycles (E4), dims (E7), inactive fields (E8)."""
    checkExpressionNames(data)
    validateExpressionStrict(data)
    ExpressionManager.addExpression(data)
    return data


def updateExpressionChecked(data: ExpressionConfiguration):
    """EXP-07: commit only if the expression and its whole dependant closure stay valid."""
    with CoreDB():
        checkExpressionNames(data)
        validateInOwnContext(data)
        ExpressionManager.updateExpression(data)
        _revalidateDependants([data.uuid]); notifyReferenceSlots('updated', data)   # raises -> rolls back
    return data


def renameExpression(uuid, newName: str):
    """EXP-08 / E6: label rename with textual propagation in one transaction.

    The uuid, the coded FO name and consumer expressionRefs do not change.  The
    output field name is pinned first when it derives from the label and the
    expression has consumers (D-4), so the rename cannot move the field.
    """
    from foamflow.base.expressions.symbols import rename_identifier
    from foamflow.openfoam.function_objects.expression_resolver import expression_field_name
    exprs = ExpressionManager.getExpressions()
    target = next((x for x in exprs if str(x.uuid) == str(uuid)), None)
    if target is None:
        raise LookupError(f'expression {uuid} not found')
    old = target.name
    if newName == old:
        return target
    consumers = expressionReferences(uuid)
    with CoreDB():
        if not target.fieldName.strip() and consumers:
            target.fieldName = expression_field_name(target)
        target.name = newName
        checkExpressionNames(target)
        ExpressionManager.updateExpression(target)
        for kind, cid, _cname, _slot in consumers:
            if kind != 'expression':
                continue
            dep = next(x for x in exprs if str(x.uuid) == cid)
            dep.expressionText = rename_identifier(dep.expressionText, old, newName)
            ExpressionManager.updateExpression(dep)
        validateInOwnContext(target)
        _revalidateDependants([uuid]); notifyReferenceSlots('renamed', target, consumers, old_name=old)
    return target


def removeExpressionChecked(uuid, policy: str = 'refuse'):
    """EXP-10: refuse while any consumer references the expression."""
    from foamflow.base.expressions.errors import DependencyError
    if policy != 'refuse':
        raise ValueError(f'unsupported remove policy {policy!r} (only "refuse")')
    consumers = expressionReferences(uuid)
    if consumers:
        raise DependencyError('expression is used by ' + ', '.join(f'{k} {n}' for k, _, n, _ in consumers),
                              [n for _, _, n, _ in consumers])
    ExpressionManager.removeExpression(uuid)


class FunctionManager:
    @staticmethod
    def getFunctions():
        if not CoreDB().exists(EXPRESSIONS_XPATH):
            return []
        return [functionFromElement(e) for e in CoreDB().getElements(FUNCTION_XPATH)]

    @staticmethod
    def getFunction(uuid):
        return next((f for f in FunctionManager.getFunctions() if str(f.uuid) == str(uuid)), None)

    @staticmethod
    def _validate(fdef, functions):
        from foamflow.base.expressions.symbols import validate_function
        from foamflow.base.expressions.errors import NameCollisionError
        validate_function(fdef, {f.name: f for f in functions})
        for x in ExpressionManager.getExpressions():
            if x.name == fdef.name:
                raise NameCollisionError(fdef.name, None, f"name '{fdef.name}' is already used by an expression")
        try:
            from foamflow.base.expressions.validation import make_field_resolver
            known = make_field_resolver('')(fdef.name) is not None
        except Exception:  # noqa: BLE001 -- no case model: fields unknown
            known = False
        if known:
            raise NameCollisionError(fdef.name, None, f"name '{fdef.name}' is a case field")

    @staticmethod
    def defineFunction(fdef):
        """EXP-14: persist a typed, pure user function (E1)."""
        FunctionManager._validate(fdef, FunctionManager.getFunctions())
        with CoreDB():
            ExpressionManager.ensureBranch()
            CoreDB().addElement(EXPRESSIONS_XPATH, functionToElement(fdef))
        return fdef

    @staticmethod
    def updateFunction(fdef):
        """EXP-15: every caller is revalidated; any failure refuses the whole edit."""
        others = [f for f in FunctionManager.getFunctions() if str(f.uuid) != str(fdef.uuid)]
        FunctionManager._validate(fdef, others)
        callers = FunctionManager.callers(fdef.uuid)
        with CoreDB():
            CoreDB().replaceElement(_functionXPath(fdef.uuid), functionToElement(fdef))
            for f in FunctionManager.getFunctions():
                FunctionManager._validate(f, [g for g in FunctionManager.getFunctions()
                                              if str(g.uuid) != str(f.uuid)])
            _revalidateDependants([fdef.uuid])
        return fdef, callers

    @staticmethod
    def callers(uuid) -> list:
        """(kind, name) of every expression/function that calls function ``uuid`` directly."""
        from foamflow.base.expressions.symbols import build_dependency_graph
        exprs = ExpressionManager.getExpressions()
        funcs = FunctionManager.getFunctions()
        graph = build_dependency_graph(exprs, funcs)
        names = {str(x.uuid): ('expression', x.name) for x in exprs}
        names.update({str(f.uuid): ('function', f.name) for f in funcs})
        return [names[i] for i in sorted(graph.dependants(uuid))
                if i in names and str(uuid) in graph.edges.get(i, ())]

    @staticmethod
    def removeFunction(uuid, policy: str = 'refuse'):
        """EXP-16: refused while any expression or function calls it."""
        from foamflow.base.expressions.errors import DependencyError
        if policy != 'refuse':
            raise ValueError(f'unsupported remove policy {policy!r} (only "refuse")')
        callers = FunctionManager.callers(uuid) + functionSlotConsumers(uuid)
        if callers:
            raise DependencyError('function is called by ' + ', '.join(f'{k} {n}' for k, n in callers),
                                  [n for _, n in callers])
        with CoreDB():
            CoreDB().removeElement(_functionXPath(uuid))


# --------------------------------------------------------------------------- #
# W4 MON-EXPR (EXP-10 detach, ExpressionsAPI.detach_slot): per consumer kind,
# a detacher fn(owner_id, expression_id) removes the reference so the consumer
# stays valid.  A kind without one cannot be detached (UnsupportedError in the
# API).  Monitors detach: a function-object monitor without one expressionRef
# is still a valid monitor.
# --------------------------------------------------------------------------- #
_EXPRESSION_REFERENCE_DETACHERS: dict = {}


def register_reference_detacher(owner_kind: str, fn):
    _EXPRESSION_REFERENCE_DETACHERS[owner_kind] = fn


def reference_detachers() -> dict:
    return dict(_EXPRESSION_REFERENCE_DETACHERS)


def _detachMonitorExpressionRef(owner_id, expression_id):
    from foamflow.base.monitor.monitor import MonitorManager
    m = MonitorManager.getFunctionObjectMonitor(owner_id)
    m.expressionRefs, m.fields = _monitorSlotsWithout(m, expression_id)   # AK FU2: the output field goes too
    MonitorManager.updateFunctionObjectMonitor(m)


register_reference_detacher('monitor', _detachMonitorExpressionRef)


# --------------------------------------------------------------------------- #
# W4 BC hooks (P-BC-3/4/5).
#
# P-BC-5: an expression written for a boundary patch (it uses an E10 patch
# symbol such as x/y/z/t/ex or cellValue) is valid only in the patch context;
# rename (EXP-08), update (EXP-07) and dependant revalidation strict-validated it
# in the VOLUME context and refused it ("unknown identifier: x").  Such an
# expression is now validated in its own context: the patch symbol table
# (patch_context.patch_symbol_table, or a factory registered for 'patch').
#
# P-BC-3/4: a consumer slot may register a notifier; EXP-07 and rename call it
# with the slot's consumers inside the transaction (an exception rolls back), so
# a boundary binding can re-plan.  Deleting a user function consults every
# slot too, with a target whose ``reference_kind`` is 'function'.
# --------------------------------------------------------------------------- #
_EXPRESSION_REFERENCE_NOTIFIERS: dict = {}
_CONTEXT_TABLE_FACTORIES: dict = {}


def register_reference_notifier(owner_kind: str, fn):
    """``fn(event, expression, consumers, **info)``; event 'updated' or 'renamed' (old_name=...)."""
    _EXPRESSION_REFERENCE_NOTIFIERS[owner_kind] = fn


def register_reference_slot(owner_kind: str, fn, notify=None):  # noqa: F811
    _EXPRESSION_REFERENCE_SLOTS[owner_kind] = fn
    if notify is not None:
        register_reference_notifier(owner_kind, notify)


def reference_notifiers() -> dict:
    return dict(_EXPRESSION_REFERENCE_NOTIFIERS)


def notifyReferenceSlots(event: str, expression, consumers=None, **info):
    """Tell each notifying slot that ``expression`` changed; only slots with consumers are called."""
    for kind, fn in list(_EXPRESSION_REFERENCE_NOTIFIERS.items()):
        if consumers is None:
            slot = _EXPRESSION_REFERENCE_SLOTS.get(kind)
            mine = list(slot(expression)) if slot is not None else []
        else:
            mine = [c for c in consumers if c[0] == kind]
        if mine:
            fn(event, expression, mine, **info)


class FunctionReferenceTarget:
    """What a reference slot is asked about when a user function is deleted."""
    reference_kind = 'function'

    def __init__(self, fdef):
        self.function = fdef
        self.uuid = fdef.uuid
        self.name = fdef.name


def functionSlotConsumers(uuid) -> list:
    """(kind, name) of every non-expression slot consumer of user function ``uuid`` (P-BC-4).

    Expression callers come from FunctionManager.callers; a slot that reads an
    expression-only attribute (AttributeError) tracks no functions.
    """
    fdef = next((f for f in FunctionManager.getFunctions() if str(f.uuid) == str(uuid)), None)
    if fdef is None:
        return []
    target = FunctionReferenceTarget(fdef)
    out = []
    for kind, fn in list(_EXPRESSION_REFERENCE_SLOTS.items()):
        if kind == 'expression':
            continue
        try:
            found = fn(target)
        except AttributeError:
            continue
        out.extend((k, n) for k, _i, n, _s in found)
    return out


def register_context_table(context: str, factory):
    """``factory(region, field_resolver=...) -> SymbolTable`` for an expression context."""
    _CONTEXT_TABLE_FACTORIES[context] = factory


def _patchTableFactory():
    if 'patch' in _CONTEXT_TABLE_FACTORIES:
        return _CONTEXT_TABLE_FACTORIES['patch']
    try:
        from foamflow.base.expressions.patch_context import patch_symbol_table
    except ImportError:
        return None
    return patch_symbol_table


def _usesPatchSymbols(text: str) -> bool:
    import re
    from foamflow.base.expressions.symbols import RESERVED_PATCH_SYMBOLS
    names = set(re.findall(r'(?<![\w.])([A-Za-z_]\w*)', text or ''))
    return bool(names & RESERVED_PATCH_SYMBOLS)


def validatePatchContext(data: ExpressionConfiguration, table):
    """E2-E8 in the patch context: names, saved-expression inlining, types (E10 allows constants), dims."""
    from foamflow.base.expressions.parser import parse
    from foamflow.base.expressions.type_checker import check_type
    from foamflow.base.expressions.dimensions import Dimensions, infer_dims
    from foamflow.base.expressions.symbols import referenced_names, inline_calls
    from foamflow.base.expressions.ast_model import FieldRef, Component, UnaryOp, BinOp, Call
    from foamflow.base.expressions.errors import CycleError, DependencyError, DimensionError
    from foamflow.base.expressions import ExpressionTypeError
    from dataclasses import replace
    node = parse(data.expressionText, table)
    for n in referenced_names(node):
        if table.lookup(n) is None and n not in table.functions:
            raise ExpressionTypeError(f'unknown identifier in the patch context: {n}', None)

    def inline(n, stack):
        if isinstance(n, FieldRef):
            sym = table.lookup(n.name)
            if sym is not None and sym.kind == 'expression' and n.name != data.name:
                if n.name in stack:
                    raise CycleError(list(stack[stack.index(n.name):]) + [n.name])
                if n.name in table.errors:
                    raise DependencyError(f"expression '{n.name}' is invalid in the patch context: "
                                          f'{table.errors[n.name]}', [n.name])
                return inline(parse(table.expression_texts.get(n.name, ''), table), stack + (n.name,))
            return n
        if isinstance(n, Component):
            return replace(n, field=inline(n.field, stack))
        if isinstance(n, UnaryOp):
            return replace(n, operand=inline(n.operand, stack))
        if isinstance(n, BinOp):
            return replace(n, left=inline(n.left, stack), right=inline(n.right, stack))
        if isinstance(n, Call):
            return replace(n, args=tuple(inline(a, stack) for a in n.args))
        return n

    inlined = inline_calls(inline(node, (data.name,)), table.functions)
    rtype = check_type(inlined, table, allow_constant=True)
    inferred = infer_dims(inlined, table)
    declared = Dimensions.try_parse(data.dimensions)
    if declared is not None and inferred is not None and inferred != declared:
        raise DimensionError(f'expression has dimensions {inferred}, declared {declared}', None,
                             expected=declared, got=inferred)
    return rtype, inferred


def validateInOwnContext(data: ExpressionConfiguration):
    """Strict validation in the expression's own context: volume, or patch for a patch-only one (P-BC-5)."""
    try:
        return validateExpressionStrict(data)
    except Exception as volume_error:  # noqa: BLE001 -- re-raised unless the patch context accepts it
        if not _usesPatchSymbols(data.expressionText):
            raise
        factory = _patchTableFactory()
        if factory is None:
            raise
        from foamflow.base.expressions.validation import make_field_resolver
        region = data.region or ''
        table = factory(region, field_resolver=make_field_resolver(region))
        try:
            return validatePatchContext(data, table)
        except Exception as patch_error:  # noqa: BLE001
            raise patch_error from volume_error


# --------------------------------------------------------------------------- #
# W4 BC hook (P-BC-4, explicit form): a consumer kind that references user
# functions registers fn(fdef) -> [(kind, id, name, slot)] here; deleting a
# user function (FunctionManager.removeFunction / API remove_function) is
# refused while any such slot -- or any expression-reference slot answering
# for a FunctionReferenceTarget -- names a consumer.
# --------------------------------------------------------------------------- #
_FUNCTION_REFERENCE_SLOTS: dict = {}


def register_function_reference_slot(owner_kind: str, fn):
    _FUNCTION_REFERENCE_SLOTS[owner_kind] = fn


_functionSlotConsumersOfExpressionSlots = functionSlotConsumers


def functionSlotConsumers(uuid) -> list:  # noqa: F811
    """(kind, name) of every slot consumer of user function ``uuid`` (P-BC-4)."""
    out = list(_functionSlotConsumersOfExpressionSlots(uuid))
    fdef = next((f for f in FunctionManager.getFunctions() if str(f.uuid) == str(uuid)), None)
    if fdef is not None:
        for _kind, fn in list(_FUNCTION_REFERENCE_SLOTS.items()):
            out.extend((k, n) for k, _i, n, _s in fn(fdef))
    return list(dict.fromkeys(out))


# --------------------------------------------------------------------------- #
# AK FU2: a monitor detach drops the expression's OUTPUT FIELD with its id, as
# the report detach of AH RF does (results_api/_expression_refs.detach_report);
# the monitor no longer asks for a field nothing writes.  A field another
# expression of the same monitor still produces is kept.
# --------------------------------------------------------------------------- #
def _expressionOutputField(expression_id) -> str:
    from foamflow.openfoam.function_objects.expression_resolver import expression_field_name
    x = next((e for e in ExpressionManager.getExpressions() if str(e.uuid) == str(expression_id)), None)
    return expression_field_name(x) if x is not None else ''


def _monitorSlotsWithout(monitor, expression_id):
    """(expressionRefs, fields) of ``monitor`` with ``expression_id`` and its output field removed."""
    eid = str(expression_id)
    refs = [r for r in monitor.expressionRefs if str(r) != eid]
    field = _expressionOutputField(eid)
    still = {_expressionOutputField(r) for r in refs}
    fields = [f for f in monitor.fields if not (field and str(f) == field and field not in still)]
    return refs, fields

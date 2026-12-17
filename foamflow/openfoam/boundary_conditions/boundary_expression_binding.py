# -*- coding: utf-8 -*-
"""Plan / record / staleness of executable boundary-expression bindings (W4 BC).

No Qt.  Owner: BC.  The ONE planning path shared by the API
(``setup_options().boundary_expressions``) and the GUI (``CustomBCEditor``'s
"Bind expression"), so the record the API writes and the record the editor
writes are produced by the same function.

A binding is ``(bcid, field) <- source``, where the source is exactly one of

* ``expression_id`` -- a saved expression (by uuid; a rename keeps the binding),
* ``function_call`` -- a user-function call such as ``parabola(y/m_)*mps_*ex``,
* ``text``          -- an inline patch-context expression.

Planning = resolve the patch and target field, consult the offer rule,
validate in the patch context (:mod:`foamflow.base.expressions.patch_context`)
and generate the ``codedFixedValue`` entry (:mod:`...boundary_codegen`, D-5).
"""
from __future__ import annotations

import logging; from foamflow.openfoam.generation_report import writer_fault
import hashlib
import re
from dataclasses import dataclass, field as dc_field
from pathlib import Path
from typing import Optional

from foamflow.base.expressions.ast_model import FType
from foamflow.base.expressions.boundary_codegen import CODEGEN_VERSION, generate_boundary_code
from foamflow.base.expressions.dimensions import Dimensions
from foamflow.base.expressions.patch_context import (TARGET_CLASSES, binding_offer, field_class_from_header,
                                                     patch_symbol_table, validate_patch_expression)

RECORD_KEYS = ('expression_id', 'function_call', 'text', 'declared_dims', 'result_type', 'generated_sha256',
               'codegen_version', 'patch', 'region', 'source_text', 'expression_ids', 'function_ids',
               'compile_ok', 'compile_checked_sha256')


@dataclass(frozen=True)
class BindingSpec:
    text: Optional[str] = None
    expression_id: Optional[str] = None
    function_call: Optional[str] = None
    declared_dims: Optional[str] = None

    @classmethod
    def from_record(cls, rec: dict) -> 'BindingSpec':
        return cls(text=rec.get('text'), expression_id=rec.get('expression_id'),
                   function_call=rec.get('function_call'), declared_dims=rec.get('declared_dims'))

    def kind(self) -> str:
        given = [k for k, v in (('expression_id', self.expression_id), ('function_call', self.function_call),
                                ('text', self.text)) if v not in (None, '')]
        if len(given) != 1:
            raise ValueError('a binding names exactly one of expression_id, function_call, text '
                             f'(got {", ".join(given) or "none"})')
        return given[0]


@dataclass
class PatchTarget:
    bcid: int
    region: str
    patch: str
    boundary_type: str
    mesh_type: str
    field: str
    field_class: Optional[str]
    ftype: Optional[FType]
    dims: Optional[Dimensions]


@dataclass
class BindingPlan:
    ok: bool
    errors: list = dc_field(default_factory=list)
    target: Optional[PatchTarget] = None
    source_text: str = ''
    validation: object = None
    code: object = None                 # BoundaryCode
    record: dict = dc_field(default_factory=dict)

    def first_code(self) -> str:
        return self.errors[0]['code'] if self.errors else ''


def _err(code, message, path='binding', **extra):
    e = {'path': path, 'code': code, 'message': str(message)}
    e.update(extra)
    return e


# --------------------------------------------------------------------------- #
# Target resolution
# --------------------------------------------------------------------------- #
def _time_dir(case_root: Path) -> Path:
    return Path(case_root) / '0'


def field_file(case_root: Path, region: str, field: str) -> Path:
    base = _time_dir(case_root)
    return base / region / field if region else base / field


def target_field_info(case_root, region: str, field: str, resolver=None) -> tuple:
    """``(field_class, FType|None, Dimensions|None)``: the 0/ header first, then the product resolver."""
    cls, dims = None, None
    if case_root is not None:
        p = field_file(case_root, region, field)
        try:
            with open(p, 'rb') as f:     # FF-1116r: the header only, not the whole field file
                head = f.read(8192).decode('latin-1')
            cls, dims = field_class_from_header(head)
        except OSError:
            pass
    if resolver is not None:
        if cls is None:
            try:
                ft = resolver(field)
            except Exception:  # noqa: BLE001
                ft = None
            cls = {FType.SCALAR: 'volScalarField', FType.VECTOR: 'volVectorField'}.get(ft)
        if dims is None:
            try:
                dims = resolver.dims_of(field)
            except Exception:  # noqa: BLE001
                dims = None
    return cls, TARGET_CLASSES.get(cls), dims


def mesh_patch_type(case_root, region: str, patch: str) -> Optional[str]:
    """The patch type in ``constant/<region>/polyMesh/boundary`` (None if no mesh)."""
    if case_root is None:
        return None
    from .boundary_expression_runtime import poly_boundary
    pm = Path(case_root, 'constant', region, 'polyMesh') if region else Path(case_root, 'constant', 'polyMesh')
    try:
        return poly_boundary(pm).get(patch, (None,))[0]
    except (OSError, ValueError):
        return None


def resolve_target(bcid, field: str, *, case_root=None, resolver=None) -> PatchTarget:
    """Read the patch from CoreDB (``LookupError`` when the bcid does not exist)."""
    from foamflow.coredb.boundary_db import BoundaryDB
    try:
        name = BoundaryDB.getBoundaryName(bcid)
    except Exception as e:  # noqa: BLE001 -- CoreDB raises on a missing xpath
        raise LookupError(f'boundary {bcid} does not exist') from e
    if not name:
        raise LookupError(f'boundary {bcid} does not exist')
    region = BoundaryDB.getBoundaryRegion(bcid) or ''
    btype = BoundaryDB.getBoundaryType(bcid)
    mesh = mesh_patch_type(case_root, region, name) or BoundaryDB.getGeometryType(btype).value
    cls, ftype, dims = target_field_info(case_root, region, field, resolver)
    return PatchTarget(int(bcid), region, name, btype.value, mesh, field, cls, ftype, dims)


# --------------------------------------------------------------------------- #
# Source text
# --------------------------------------------------------------------------- #
def source_text(spec: BindingSpec, expressions=None) -> str:
    """The patch-context text the binding evaluates (expression bindings use the current NAME)."""
    kind = spec.kind()
    if kind == 'text':
        return str(spec.text)
    if kind == 'function_call':
        return str(spec.function_call)
    if expressions is None:
        from foamflow.base.expression.expression import ExpressionManager
        expressions = ExpressionManager.getExpressions()
    for e in expressions:
        if str(e.uuid) == str(spec.expression_id):
            return e.name
    raise KeyError(f'saved expression {spec.expression_id} does not exist')


def _declared(spec: BindingSpec, expressions) -> Optional[str]:
    if spec.declared_dims:
        return spec.declared_dims
    if spec.expression_id and expressions is not None:
        for e in expressions:
            if str(e.uuid) == str(spec.expression_id):
                return getattr(e, 'dimensions', None)
    return None


def region_patch_names(region: str, case_root=None) -> list:
    """The patches of ``region`` (CoreDB boundary conditions, else ``polyMesh/boundary``): X1b feedback targets."""
    names = []
    try:
        from foamflow.coredb import coredb
        names = [n for (_i, n, _t) in coredb.CoreDB().getBoundaryConditions(region)]
    except Exception:  # noqa: BLE001 -- no CoreDB: fall back to the mesh
        names = []
    if not names and case_root is not None:
        from .boundary_expression_runtime import poly_boundary
        pm = Path(case_root, 'constant', region, 'polyMesh') if region else Path(case_root, 'constant', 'polyMesh')
        try:
            names = list(poly_boundary(pm))
        except (OSError, ValueError):
            names = []
    return names


def build_table(target: PatchTarget, *, expressions=None, functions=None, resolver=None, load_saved=True,
                case_root=None):
    return patch_symbol_table(target.region, field_resolver=resolver, expressions=expressions,
                              functions=functions, load_saved=load_saved,
                              patch_names=region_patch_names(target.region, case_root))


# --------------------------------------------------------------------------- #
# Plan
# --------------------------------------------------------------------------- #
def plan_binding(spec: BindingSpec, target: PatchTarget, table, *, expressions=None) -> BindingPlan:
    """Every pre-run refusal, then the generated codedFixedValue (BCX-03/04)."""
    out = BindingPlan(ok=False, target=target)
    try:
        kind = spec.kind()
    except ValueError as e:
        out.errors.append(_err('binding_source', e))
        return out
    offered, reason = binding_offer(target.boundary_type, target.mesh_type, target.field)
    if not offered:
        out.errors.append(_err('patch_type', reason, path='bcid'))
        return out
    if target.ftype is None:
        out.errors.append(_err('wrong_field_type',
                               f"'{target.field}' on '{target.patch}' is not a volScalarField/volVectorField "
                               f"of this case (class {target.field_class or 'unknown'})", path='field'))
        return out
    try:
        if kind == 'expression_id':
            text = _expression_name(spec.expression_id, table, expressions)
        else:
            text = source_text(spec, expressions)
    except KeyError as e:
        out.errors.append(_err('missing_symbol', str(e).strip('"\''), path='expression_id'))
        return out
    if kind == 'function_call' and not re.match(r'^\s*[A-Za-z_]\w*\s*\(', text):
        out.errors.append(_err('binding_source', 'function_call must be a call such as f(y/m_)*mps_*ex',
                               path='function_call'))
        return out
    out.source_text = text
    v = validate_patch_expression(text, table, target_field=target.field, target_type=target.ftype,
                                  target_dims=target.dims, declared_dims=_declared(spec, expressions),
                                  target_patch=target.patch)
    out.validation = v
    if not v.ok:
        out.errors.extend(v.errors)
        return out
    if target.dims is None:
        out.errors.append(_err('dimensions', f"the dimensions of '{target.field}' are unknown; "
                               'the result cannot be checked', path='field'))
        return out
    field_types = {f: table(f) for f in tuple(v.fields) + tuple(v.cell_fields) + tuple(s[1] for s in v.patch_stats)}
    # A binding stored by expression id is label-free (§12.2: a rename keeps it), so the
    # generated text -- its comment, coded name and sha -- is keyed on the expression's
    # content, never on its label.
    gen_text = table.expression_texts.get(text, text) if kind == 'expression_id' else text
    code = generate_boundary_code(v, field=target.field, patch=target.patch, target_type=target.ftype,
                                  expression_text=gen_text, field_types=field_types, bcid=target.bcid)
    out.code = code
    out.record = {
        'expression_id': str(spec.expression_id) if spec.expression_id else None,
        'function_call': spec.function_call if kind == 'function_call' else None,
        'text': spec.text if kind == 'text' else None,
        'declared_dims': spec.declared_dims,
        'result_type': v.result_type.name.lower(),
        'generated_sha256': code.sha256,
        'codegen_version': CODEGEN_VERSION,
        'patch': target.patch,
        'region': target.region,
        'source_text': text,
        'dims': str(v.dims),
        'fields': list(v.fields),
        'cell_fields': list(v.cell_fields),
        'patch_stats': [list(s) for s in v.patch_stats],
        'patch_symbols': list(v.patch_symbols),
        'functions': list(v.function_names),
        'expressions': list(v.expression_names),
        # name -> id of every saved expression / user function the text names, so a
        # later rename is followed (the rename hook) and a delete is refused by id.
        'expression_ids': _symbol_ids(table, v.expression_names, expressions),
        'function_ids': _function_ids(table, v.function_names),
        'compile_ok': None,
        'compile_checked_sha256': None,
    }
    out.ok = True
    return out


def _symbol_ids(table, names, expressions=None) -> dict:
    out = {}
    by_name = {e.name: str(e.uuid) for e in (expressions or ())}
    for n in names:
        sym = table.lookup(n)
        if sym is not None and getattr(sym, 'id', None) is not None:
            out[n] = str(sym.id)
        elif n in by_name:
            out[n] = by_name[n]
    return out


def _function_ids(table, names) -> dict:
    out = {}
    for n in names:
        f = (getattr(table, 'functions', None) or {}).get(n)
        if f is not None and getattr(f, 'uuid', None) is not None:
            out[n] = str(f.uuid)
    return out



def make_resolver(region: str):
    """The product field resolver of ``region`` (None when no case model can be built)."""
    try:
        from foamflow.base.expressions.validation import make_field_resolver
        return make_field_resolver(region)
    except Exception:  # noqa: BLE001
        return None


def plan_for(bcid, field: str, spec: BindingSpec, *, case_root=None, expressions=None, functions=None,
             resolver=None) -> BindingPlan:
    """THE planning entry point (API BCX-03/04/05 and the editor's Bind button).

    Never raises on content: a missing patch is the refusal ``missing_patch``.
    """
    try:
        from foamflow.coredb.boundary_db import BoundaryDB
        region = BoundaryDB.getBoundaryRegion(bcid) or ''
        exists = bool(BoundaryDB.getBoundaryName(bcid))
    except Exception:  # noqa: BLE001 -- CoreDB raises on a missing element
        exists = False
    if not exists:
        return BindingPlan(ok=False, errors=[_err('missing_patch', f'boundary {bcid} does not exist', path='bcid')])
    if resolver is None:
        resolver = make_resolver(region)
    target = resolve_target(bcid, field, case_root=case_root, resolver=resolver)
    table = build_table(target, expressions=expressions, functions=functions, resolver=resolver,
                        load_saved=expressions is None or functions is None, case_root=case_root)
    return plan_binding(spec, target, table, expressions=expressions)

def _expression_name(expression_id, table, expressions) -> str:
    if expressions:
        for e in expressions:
            if str(e.uuid) == str(expression_id):
                return e.name
    for s in table.expression_symbols():
        if str(s.id) == str(expression_id):
            return s.name
    # a saved expression of another region is not in the table's visible set
    raise KeyError(f'saved expression {expression_id} does not exist in this region')


def is_stale(record: dict, plan: BindingPlan) -> tuple:
    """``(stale, reason)``: the stored generated text differs from a fresh plan (BCX-06)."""
    if record.get('codegen_version') != CODEGEN_VERSION:
        return True, f"codegen version {record.get('codegen_version')} != {CODEGEN_VERSION}"
    if not plan.ok:
        return True, f'the binding no longer validates: {plan.errors[0]["message"]}'
    if plan.code.sha256 != record.get('generated_sha256'):
        return True, 'the source changed since the binding was generated'
    return False, ''


def generation_refusal(record: dict, plan: Optional[BindingPlan]) -> Optional[str]:
    """Why case generation must refuse this binding (E11), or None."""
    if plan is not None:
        stale, why = is_stale(record, plan)
        if stale:
            return f'stale binding: {why}; re-plan it (bind again)'
    if record.get('forced'):
        return None
    if record.get('compile_ok') is False:
        return 'the generated codedFixedValue failed its compile check; correct it and re-run compile_check'
    if record.get('compile_ok') is not True or \
            record.get('compile_checked_sha256') != record.get('generated_sha256'):
        return ('the generated codedFixedValue is not compile-checked at its current content; '
                'run Check (compile_check) first')
    return None


def sha256_text(text: str) -> str:
    return hashlib.sha256(str(text or '').encode('utf-8')).hexdigest()



# --------------------------------------------------------------------------- #
# Case generation gate (E11) and the expression-delete reference slot (§12.2)
# --------------------------------------------------------------------------- #
class BoundaryExpressionRefused(RuntimeError):
    """Case generation refuses a stale or compile-failed binding (E11)."""

    def __init__(self, field: str, patch: str, reason: str):
        self.field, self.patch, self.reason = field, patch, reason
        super().__init__(f"boundary expression binding '{field}' on '{patch}': {reason}")


def replan_record(bcid, field: str, record: dict, *, case_root=None, expressions=None, functions=None,
                  resolver=None) -> BindingPlan:
    """A fresh plan of a stored record (stale detection)."""
    return plan_for(bcid, field, BindingSpec.from_record(record), case_root=case_root, expressions=expressions,
                    functions=functions, resolver=resolver)


def check_generation(model, field: str, boundaries, *, case_root=None) -> None:
    """Raise :class:`BoundaryExpressionRefused` for the first binding of ``field``
    (over ``boundaries`` = ``[(bcid, name, type)]``) that generation must refuse."""
    from .custom_bc_model import CustomBCModel
    if not isinstance(model, CustomBCModel):
        return
    if model.expression_bindings():
        sync_bindings(model, case_root=case_root if case_root is not None else model.case_root)
    resolver = None
    for bcid, name, _t in boundaries:
        rec = model.expression_binding(bcid, field)
        if rec is None:
            continue
        if resolver is None:
            try:
                from foamflow.base.expressions.validation import make_field_resolver
                resolver = make_field_resolver(rec.get('region', ''))
            except Exception:  # noqa: BLE001
                resolver = None
        plan = replan_record(bcid, field, rec, case_root=case_root if case_root is not None else model.case_root,
                             resolver=resolver)
        why = generation_refusal(rec, plan)
        if why:
            raise BoundaryExpressionRefused(field, name, why)


def _open_model():
    try:
        from foamflow.openfoam.file_system import FileSystem
        from .custom_bc_model import CustomBCModel
        root = FileSystem.caseRoot()
        if root is None:
            return None
        return CustomBCModel(Path(root))
    except Exception as exc:  # noqa: BLE001 -- no case open
        writer_fault('boundary_expression_binding._open_model', exc, dropped=True); return None


def _consumer(bcid, field, rec) -> tuple:
    return ('bc_binding', f'{bcid}:{field}', f"{rec.get('patch', bcid)}/{field}", 'expressionBindings')


def bc_binding_consumers(expression) -> list:
    """Reference slot ``'bc_binding'``: bindings that read the saved ``expression``.

    A user-function target (``reference_kind == 'function'``) is answered by
    :func:`bc_function_consumers` (registered as the function slot), so a
    function never matches a binding through an expression of the same name.
    """
    if getattr(expression, 'reference_kind', 'expression') == 'function':
        return []
    model = _open_model()
    if model is None:
        return []
    ensure_sync_listener()
    out = []
    uid = str(expression.uuid)
    for bcid, field, rec in model.expression_bindings():
        direct = str(rec.get('expression_id') or '') == uid
        by_id = uid in [str(v) for v in (rec.get('expression_ids') or {}).values()]
        if direct or by_id or expression.name in (rec.get('expressions') or ()):
            out.append(_consumer(bcid, field, rec))
    return out


def bc_function_consumers(fdef) -> list:
    """Function reference slot ``'bc_binding'`` (P-BC-4): bindings that call user function ``fdef``.

    Matched by uuid (``function_ids``, kept across a rename by the hook) or by
    name (``functions``, a record written before ids were stored).  Deleting a
    function with a consumer is refused (EXP-16 / FunctionManager.removeFunction).
    """
    model = _open_model()
    if model is None:
        return []
    ensure_sync_listener()
    uid, name = str(fdef.uuid), fdef.name
    return [_consumer(bcid, field, rec) for bcid, field, rec in model.expression_bindings()
            if uid in [str(v) for v in (rec.get('function_ids') or {}).values()]
            or name in (rec.get('functions') or ())]


def bc_binding_notifier(event: str, expression, consumers, **info) -> None:
    """In-transaction notify (EXP-07 'updated', EXP-08 'renamed'): re-plan the bindings
    that read ``expression`` against the state about to be committed.

    A consumer binding that would no longer validate raises DependencyError, so
    the edit or rename is REFUSED and rolled back (W4-BC-03: a boundary value is
    never silently broken by an expression edit).  Nothing is written here: the
    sidecar is a file outside the CoreDB transaction, so the re-planned records
    are persisted by the commit listener (:class:`_BindingSyncListener`) only
    once the transaction has committed.
    """
    from foamflow.base.expressions.errors import DependencyError
    from .custom_bc_model import CustomBCModel
    model = _open_model()
    if model is None:
        return
    mine = {c[1] for c in consumers}
    full = CustomBCModel(model.case_root, include_library=True)
    changes = sync_bindings(full, case_root=model.case_root, save=False)
    names = {f'{b}:{f}': f"{rec.get('patch', b)}/{f}" for b, f, rec in full.expression_bindings()}
    bad = [names.get(f'{b}:{f}', f'{b}:{f}') for b, f, c in changes if c == 'stale' and f'{b}:{f}' in mine]
    if bad:
        what = 'rename' if event == 'renamed' else 'edit'
        raise DependencyError(f"the {what} of expression '{expression.name}' would invalidate the boundary "
                              f"expression binding(s) {', '.join(bad)}", bad)


# --------------------------------------------------------------------------- #
# Rename / edit hook: re-plan the bindings that depend on a changed expression
# --------------------------------------------------------------------------- #
def _dependency_signature() -> tuple:
    from foamflow.base.expression.expression import ExpressionManager, FunctionManager
    exprs = tuple(sorted((str(e.uuid), e.name, e.expressionText, str(getattr(e, 'dimensions', '')),
                          str(e.region or '')) for e in ExpressionManager.getExpressions()))
    funcs = tuple(sorted((str(f.uuid), f.name, str(f.body), repr(f.params), str(f.result_type),
                          str(f.result_dims)) for f in FunctionManager.getFunctions()))
    return exprs, funcs


def sync_bindings(model, *, case_root=None, save=True) -> list:
    """Re-plan every binding whose saved expressions / user functions changed.

    A renamed dependency is followed by id: a binding stored by expression id is
    label-free; a text / function-call binding has the old name rewritten in its
    text (AST-level, as E6 does for expressions).  An edited dependency changes
    the generated code, so the binding is re-planned and its compile check is
    reset (generation then refuses it until it is checked again).  A binding
    that no longer validates is left untouched: generation refuses it as stale.
    Returns ``[(bcid, field, 'replanned' | 'renamed' | 'stale')]``.
    """
    from foamflow.base.expression.expression import ExpressionManager, FunctionManager
    from foamflow.base.expressions.symbols import rename_identifier
    root = case_root if case_root is not None else model.case_root
    enames = {str(e.uuid): e.name for e in ExpressionManager.getExpressions()}
    fdefs = {str(f.uuid): f for f in FunctionManager.getFunctions()}
    fnames = {u: f.name for u, f in fdefs.items()}
    changes = []
    for bcid, field, rec in model.expression_bindings():
        spec = BindingSpec.from_record(rec)
        try:
            kind = spec.kind()
        except ValueError:
            continue
        renames = []
        for table, live in (('expression_ids', enames), ('function_ids', fnames)):
            for old, uid in (rec.get(table) or {}).items():
                new = live.get(str(uid))
                if new and new != old:
                    renames.append((old, new, fdefs.get(str(uid))))
        if renames and kind in ('text', 'function_call'):
            src = spec.text if kind == 'text' else spec.function_call
            # the parser must know the OLD function names to locate their calls
            known = {f.name: f for f in fdefs.values()}
            known.update({old: f for old, _new, f in renames if f is not None})
            try:
                for old, new, _f in renames:
                    src = rename_identifier(src, old, new, functions=known)
            except Exception:  # noqa: BLE001 -- left stale; generation refuses it
                changes.append((bcid, field, 'stale'))
                continue
            spec = BindingSpec(text=src if kind == 'text' else None,
                               function_call=src if kind == 'function_call' else None,
                               declared_dims=spec.declared_dims)
        plan = plan_for(bcid, field, spec, case_root=root)
        if not plan.ok:
            changes.append((bcid, field, 'stale'))
            continue
        same_code = plan.code.sha256 == rec.get('generated_sha256')
        new_rec = dict(plan.record)
        if same_code:
            if not renames and rec.get('expression_ids') is not None:
                continue
            for k in ('compile_ok', 'compile_checked_sha256', 'forced'):
                if k in rec:
                    new_rec[k] = rec[k]
        model.set_expression_binding(bcid, field, plan.code.text, new_rec)
        changes.append((bcid, field, 'renamed' if same_code else 'replanned'))
    if save and any(c[2] != 'stale' for c in changes):
        model.save(strict=True)
        try:
            from foamflow.openfoam.boundary_conditions.boundary_condition import BoundaryCondition
            BoundaryCondition.reset_custom_bc_store()
        except Exception:  # noqa: BLE001 -- the store re-reads on next access
            logging.getLogger(__name__).debug('custom BC store reset failed', exc_info=True)
    return changes


def sync_case_bindings(case_root=None) -> list:
    """:func:`sync_bindings` on the open case's sidecar (no-op without bindings)."""
    from .custom_bc_model import CustomBCModel
    if case_root is None:
        from foamflow.openfoam.file_system import FileSystem
        case_root = FileSystem.caseRoot()
    if case_root is None:
        return []
    store = Path(case_root) / CustomBCModel.STORE_FILENAME
    try:
        if 'expressionBindings' not in store.read_text(encoding='utf-8'):
            return []
    except OSError:
        return []
    model = CustomBCModel(Path(case_root), include_library=True)
    if not model.expression_bindings():
        return []
    return sync_bindings(model, case_root=case_root)


class _BindingSyncListener:
    """CoreDB transaction listener: after an outermost committed transaction that
    changed a saved expression or user function, re-plan the dependent bindings.

    Kept alongside the in-transaction notifier (:func:`bc_binding_notifier`)
    because (1) the sidecar must be written only after the commit -- a write
    from inside the transaction would survive its rollback; (2) a user-function
    edit or rename (EXP-15) has no notifier; (3) a binding that reads an
    expression only through another expression is not a direct consumer, so
    the notifier is not called for it.  A binding the listener cannot re-plan
    is left stale (generation refuses it)."""

    def __init__(self):
        self._busy = False
        self._last = {}

    def on_transaction_enter(self):
        return None

    def on_transaction_exit(self, is_rollback):
        if is_rollback or self._busy:
            return
        try:
            from foamflow.coredb import coredb
            if getattr(coredb.CoreDB(), '_backupTree', None):
                return                      # nested: wait for the outermost commit
            from foamflow.openfoam.file_system import FileSystem
            root = FileSystem.caseRoot()
            if root is None:
                return
            sig = _dependency_signature()
            key = str(root)
            if self._last.get(key) == sig:
                return
            self._busy = True
            try:
                sync_case_bindings(root)
            finally:
                self._busy = False
            self._last[key] = sig
        except Exception:  # noqa: BLE001 -- a hook must never break a commit
            import logging
            logging.getLogger(__name__).debug('binding re-plan hook failed', exc_info=True)


_SYNC_LISTENER = _BindingSyncListener()


def ensure_sync_listener() -> bool:
    """Register the rename/edit hook on the loaded CoreDB (idempotent)."""
    try:
        from foamflow.coredb import coredb
        if not coredb.loaded():
            return False
        coredb.CoreDB().registerTransactionListener(_SYNC_LISTENER)
        return True
    except Exception:  # noqa: BLE001
        return False


def register_reference_slot() -> None:
    """Register ``'bc_binding'`` through ``results().expressions`` (§12.2) with its
    in-transaction notifier; the base manager directly only when the results API
    cannot be imported.  Also registers the function slot (P-BC-4) and the patch
    context table (P-BC-5: EXP-07/08 validate a patch-only expression in it)."""
    try:
        from foamflow.services.results_api import results
        results().expressions.register_reference_slot('bc_binding', bc_binding_consumers,
                                                      notifier=bc_binding_notifier)
    except Exception:  # noqa: BLE001
        try:
            from foamflow.base.expression.expression import register_reference_slot as _register
        except Exception:  # noqa: BLE001
            return
        _register('bc_binding', bc_binding_consumers, notify=bc_binding_notifier)
    try:
        from foamflow.base.expression.expression import register_context_table, register_function_reference_slot
    except ImportError:
        return
    register_function_reference_slot('bc_binding', bc_function_consumers)
    register_context_table('patch', patch_symbol_table)


register_reference_slot()

__all__ = ['BindingSpec', 'PatchTarget', 'BindingPlan', 'resolve_target', 'target_field_info', 'mesh_patch_type',
           'source_text', 'build_table', 'plan_binding', 'is_stale', 'generation_refusal', 'field_file',
           'sha256_text', 'RECORD_KEYS', 'BoundaryExpressionRefused', 'replan_record',
           'check_generation', 'bc_binding_consumers', 'register_reference_slot', 'plan_for',
           'make_resolver', 'sync_bindings', 'sync_case_bindings', 'ensure_sync_listener',
           'bc_function_consumers', 'bc_binding_notifier']

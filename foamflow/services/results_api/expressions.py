# -*- coding: utf-8 -*-
"""``results().expressions`` -- user expressions and functions (owner MON-EXPR,
API_CONTRACTS §10, EXPRESSION_CONTRACTS E1-E9).

19 ops plus the two declared extras ``register_reference_slot`` and
``detach_slot``.  Every refusal of the base layer
(``foamflow.base.expressions``) is mapped onto the frozen taxonomy by
:func:`api_error_of`.
"""
from __future__ import annotations

import hashlib
import math
import re
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from foamflow.base.field_files import fieldPath
from ._base import SubAPI
from ._jobs import start_job
from ._tx import transaction, write_json_atomic
from .errors import (CompileError, CycleError, DependencyError, DimensionError,
                     ExpressionSyntaxErr, ExpressionTypeErr, FieldUnavailableError, InactiveFieldError,
                     NameCollisionError, NotFoundError, ReferencedError, RegionUnavailableError,
                     ResultsApiError, RuntimeExecutionError, TimeUnavailableError, UnsupportedError,
                     ValidationError)
from .types import (ObjectRef, OpReceipt, Reference, ValidationReport, _ApiValue, check_etag,
                    etag_of_element, parse_dimensions)

# ------------------------------------------------------------------ grammar tables (EXP-01)
# The typed overloads of type_checker.check_type; A1 asserts the keys equal
# parser.WHITELIST_FUNCTIONS, so the table cannot drift from the parser.
BUILTIN_SIGNATURES = {
    'mag': (('S',), 'S', ('V',), 'S'),
    'magSqr': (('S',), 'S', ('V',), 'S'),
    'sqrt': (('S',), 'S'), 'exp': (('S',), 'S'), 'log': (('S',), 'S'), 'log10': (('S',), 'S'),
    'sin': (('S',), 'S'), 'cos': (('S',), 'S'), 'tan': (('S',), 'S'), 'asin': (('S',), 'S'),
    'acos': (('S',), 'S'), 'atan': (('S',), 'S'), 'sinh': (('S',), 'S'), 'cosh': (('S',), 'S'),
    'tanh': (('S',), 'S'), 'pos': (('S',), 'S'), 'neg': (('S',), 'S'), 'sign': (('S',), 'S'),
    'pow': (('S', 'S'), 'S'), 'min': (('S', 'S'), 'S'), 'max': (('S', 'S'), 'S'),
    'atan2': (('S', 'S'), 'S'),
}
OPERATOR_SIGNATURES = {
    '+': ((('S', 'S'), 'S'), (('V', 'V'), 'V')),
    '-': ((('S', 'S'), 'S'), (('V', 'V'), 'V')),
    '*': ((('S', 'S'), 'S'), (('S', 'V'), 'V'), (('V', 'S'), 'V')),
    '/': ((('S', 'S'), 'S'), (('V', 'S'), 'V')),
    'unary -': ((('S',), 'S'), (('V',), 'V')),
    'unary +': ((('S',), 'S'), (('V',), 'V')),
}
COMPONENT_RULE = ('.x/.y/.z on a resolved vector symbol gives a scalar; a dotted name that is a symbol '
                  '(alpha.water) is one name (E2)')
SPEC_KEYS = ('name', 'text', 'dimensions', 'field_name', 'region')
FUNCTION_KEYS = ('name', 'params', 'body', 'result_type', 'result_dims', 'description')
OUTPUTS_RECORD = ('results', '.expression_outputs.json')


# ------------------------------------------------------------------ values
@dataclass(frozen=True)
class ExpressionRecord(_ApiValue):
    id: str
    name: str
    text: str
    declared_dims: str
    inferred_dims: Optional[str]
    field_name: str
    region: str
    result_type: Optional[str]
    depends_on: tuple
    valid: bool
    error: str
    etag: str


@dataclass(frozen=True)
class FunctionRecord(_ApiValue):
    id: str
    name: str
    signature: str
    params: tuple
    body: str
    result_type: str
    result_dims: Optional[str]
    description: str
    callers: tuple
    etag: str


@dataclass(frozen=True)
class FieldArray(_ApiValue):
    expression_id: str
    field_name: str
    time: str
    region: str
    association: str
    values: tuple
    shape: tuple
    finite_mask: tuple
    dimensions: Optional[tuple]
    source_file: str
    sha256: str
    note: str = ''


@dataclass(frozen=True)
class MaterializationReceipt(_ApiValue):
    ids: tuple
    times: tuple
    files: tuple            # ({'path', 'sha256', 'expression_id', 'time'}, ...)
    generation: int
    record: str


# ------------------------------------------------------------------ error mapping
def _span(exc):
    span = getattr(exc, 'span', None)
    if span:
        return list(span)
    col = getattr(exc, 'col_offset', None)
    return None if col is None else [col, col + 1]


def api_error_of(exc, path: str = 'text') -> Exception:
    """The frozen-taxonomy error for a base-layer refusal (returned, not raised)."""
    from foamflow.base.expressions import ExpressionSyntaxError, ExpressionTypeError
    from foamflow.base.expressions import errors as B
    if isinstance(exc, ResultsApiError):
        return exc
    msg = str(getattr(exc, 'msg', '') or exc)
    one = {'path': path, 'message': msg}
    if _span(exc) is not None:
        one['span'] = _span(exc)
    if isinstance(exc, str):
        code = 'dimensions_syntax' if 'Dimension string' in exc else 'invalid'
        return ValidationError(errors=[{'path': 'dimensions' if code == 'dimensions_syntax' else path,
                                        'code': code, 'message': exc}])
    if isinstance(exc, ExpressionSyntaxError):
        return ExpressionSyntaxErr(errors=[one])
    if isinstance(exc, B.DimensionError):
        return DimensionError(errors=[dict(one, expected=str(exc.expected), got=str(exc.got))])
    if isinstance(exc, ExpressionTypeError):
        return ExpressionTypeErr(errors=[one])
    if isinstance(exc, B.InactiveFieldError):
        return InactiveFieldError(errors=[dict(one, field=exc.field, via=exc.via or '')])
    if isinstance(exc, B.NameCollisionError):
        return NameCollisionError(errors=[dict(one, path='name', name=exc.name)])
    if isinstance(exc, B.CycleError):
        return CycleError(msg, cycle=[str(c) for c in exc.cycle])
    if isinstance(exc, B.DependencyError):
        return DependencyError(msg, missing=list(exc.dependants))
    if isinstance(exc, B.InlineSizeError):
        return ValidationError(errors=[dict(one, code='inline_size')])
    if isinstance(exc, B.FunctionDefinitionError):
        return ValidationError(errors=[dict(one, path='function', code='function_definition')])
    if isinstance(exc, LookupError):
        return NotFoundError(msg)
    if isinstance(exc, ValueError):
        return ValidationError(errors=[dict(one, code='invalid')])
    return exc


@contextmanager
def _tx_mapped(path='text'):
    """A transaction whose base-layer refusals leave as taxonomy errors, not PersistenceError."""
    with transaction():
        try:
            yield
        except ResultsApiError:
            raise
        except Exception as exc:  # noqa: BLE001 -- mapped onto the taxonomy, rolled back
            _raise_mapped(exc, path)


def _raise_mapped(exc, path='text'):
    mapped = api_error_of(exc, path)
    if mapped is exc:
        raise exc
    raise mapped from (exc if isinstance(exc, BaseException) else None)


# ------------------------------------------------------------------ model access
def _mgr():
    from foamflow.base.expression import expression
    return expression


def _expressions():
    return _mgr().ExpressionManager.getExpressions()


def _find(eid):
    x = next((e for e in _expressions() if str(e.uuid) == str(eid)), None)
    if x is None:
        raise NotFoundError(f'expression {eid} not found', id=str(eid))
    return x


def _find_function(fid):
    f = _mgr().FunctionManager.getFunction(str(fid))
    if f is None:
        raise NotFoundError(f'function {fid} not found', id=str(fid))
    return f


def _etag_at(xpath) -> str:
    from foamflow.coredb import coredb
    return etag_of_element(coredb.CoreDB().getElement(xpath))


def _expr_etag(eid) -> str:
    return _etag_at(f'{_mgr().EXPRESSION_XPATH}[uuid="{eid}"]')


def _func_etag(fid) -> str:
    return _etag_at(f'{_mgr().FUNCTION_XPATH}[uuid="{fid}"]')


def _field_name(x) -> str:
    from foamflow.openfoam.function_objects.expression_resolver import expression_field_name
    return expression_field_name(x)


def _graph():
    from foamflow.base.expressions.symbols import build_dependency_graph
    return build_dependency_graph(_expressions(), _mgr().FunctionManager.getFunctions())


def _record(x, graph=None) -> ExpressionRecord:
    from foamflow.base.expressions.validation import make_field_resolver, validate
    graph = graph or _graph()
    try:
        res = validate(x.expressionText, make_field_resolver(x.region or ''), x.dimensions,
                       expr_id=x.uuid, name=x.name, region=x.region or '')
        ok, err = res.ok, (res.errors[0] if res.errors else '')
        rtype = None if res.result_type is None else res.result_type.name.lower()
        inferred = None if res.inferred_dimensions is None else str(res.inferred_dimensions)
    except Exception as exc:  # noqa: BLE001 -- a broken saved expression is reported, not raised
        ok, err, rtype, inferred = False, str(exc), None, None
    deps = tuple(graph.nodes.get(i, ('', i))[1] for i in graph.direct_deps(str(x.uuid)))
    return ExpressionRecord(id=str(x.uuid), name=x.name, text=x.expressionText, declared_dims=x.dimensions,
                            inferred_dims=inferred, field_name=_field_name(x), region=x.region or '',
                            result_type=rtype, depends_on=deps, valid=ok, error=err, etag=_expr_etag(x.uuid))


def _function_record(f) -> FunctionRecord:
    callers = tuple(f'{k}:{n}' for k, n in _mgr().FunctionManager.callers(f.uuid))
    return FunctionRecord(id=str(f.uuid), name=f.name, signature=f.signature(),
                          params=tuple({'name': p.name, 'type': p.type, 'dims': p.dims} for p in f.params),
                          body=f.body, result_type=f.result_type, result_dims=f.result_dims,
                          description=f.description or '', callers=callers, etag=_func_etag(f.uuid))


def _check_keys(spec, allowed, errs):
    if not isinstance(spec, dict):
        errs.append({'path': '', 'code': 'shape', 'message': 'spec must be a dict'})
        return
    for k in spec:
        if k not in allowed:
            errs.append({'path': k, 'code': 'unknown_key', 'message': f'{k!r} is not an option'})


def _config_from(spec, existing=None):
    """ExpressionConfiguration for ``spec`` (validation of shape only)."""
    import copy
    E = _mgr()
    errs = []
    _check_keys(spec, SPEC_KEYS, errs)
    if errs:
        raise ValidationError(errors=errs)
    if existing is None:
        from uuid import uuid4
        cfg = E.ExpressionConfiguration(uuid4(), '', '')
    else:
        cfg = copy.deepcopy(existing)
    if 'name' in spec:
        cfg.name = str(spec['name'] or '').strip()
    if 'text' in spec:
        cfg.expressionText = str(spec['text'] or '').strip()
    if 'dimensions' in spec:
        d = spec['dimensions']
        cfg.dimensions = ('[' + ' '.join(str(int(v)) for v in d) + ']') if isinstance(d, (tuple, list)) \
            else str(d or '').strip()
    if 'field_name' in spec:
        cfg.fieldName = str(spec['field_name'] or '').strip()
    if 'region' in spec:
        cfg.region = str(spec['region'] or '').strip()
    if not cfg.name:
        errs.append({'path': 'name', 'code': 'required', 'message': 'name is required'})
    elif not re.match(r'^[A-Za-z_][A-Za-z0-9_.]*$', cfg.name) or '"' in cfg.name:
        errs.append({'path': 'name', 'code': 'name_syntax',
                     'message': f"name {cfg.name!r} is not an identifier (letters, digits, '_', '.')"})
    if not cfg.expressionText:
        errs.append({'path': 'text', 'code': 'expression_syntax', 'message': 'Empty expression'})
    if cfg.fieldName and not re.match(r'^[A-Za-z_][A-Za-z0-9_]*$', cfg.fieldName):
        errs.append({'path': 'field_name', 'code': 'name_syntax',
                     'message': f'field name {cfg.fieldName!r} is not a valid OpenFOAM field name'})
    if cfg.dimensions or 'dimensions' in spec:
        try:
            dims = parse_dimensions(cfg.dimensions)
        except Exception:  # noqa: BLE001 -- any parse refusal is the one dimensions_syntax error
            dims = ()
        if dims is None:
            errs.append({'path': 'dimensions', 'code': 'required', 'message': 'dimensions are required'})
        elif len(dims) != 7 or not all(isinstance(v, int) for v in dims):
            errs.append({'path': 'dimensions', 'code': 'dimensions_syntax',
                         'message': 'Dimension string must be 7 integers enclosed in square brackets.'})
    if cfg.region:
        from foamflow.coredb import coredb
        if cfg.region not in coredb.CoreDB().getRegions():
            raise RegionUnavailableError(f'no region {cfg.region!r}', region=cfg.region)
    if errs:
        if all(e['code'] == 'expression_syntax' for e in errs):
            raise ExpressionSyntaxErr(errors=errs)
        raise ValidationError(errors=errs)
    return cfg


def _function_from(spec, existing=None):
    import copy
    from uuid import uuid4
    from foamflow.base.expressions.symbols import FunctionDef, Param
    errs = []
    _check_keys(spec, FUNCTION_KEYS, errs)
    if errs:
        raise ValidationError(errors=errs)
    f = copy.deepcopy(existing) if existing is not None else FunctionDef(uuid4(), '', (), '')
    if 'name' in spec:
        f.name = str(spec['name'] or '').strip()
    if 'body' in spec:
        f.body = str(spec['body'] or '').strip()
    if 'result_type' in spec:
        f.result_type = str(spec['result_type'] or 'scalar').lower()
    if 'result_dims' in spec:
        f.result_dims = (str(spec['result_dims']).strip() or None) if spec['result_dims'] is not None else None
    if 'description' in spec:
        f.description = str(spec['description'] or '')
    if 'params' in spec:
        params = []
        for i, p in enumerate(spec['params'] or ()):
            if isinstance(p, dict):
                params.append(Param(str(p.get('name', '')), str(p.get('type', 'scalar')).lower(),
                                    p.get('dims') or None))
            elif isinstance(p, (tuple, list)) and p:
                params.append(Param(*[str(v) if v is not None else None for v in p]))
            else:
                errs.append({'path': f'params[{i}]', 'code': 'shape', 'message': 'a param is {name, type, dims?}'})
        f.params = tuple(params)
    if f.result_type not in ('scalar', 'vector'):
        errs.append({'path': 'result_type', 'code': 'choice', 'message': "result_type is 'scalar' or 'vector'"})
    for i, p in enumerate(f.params):
        if p.type not in ('scalar', 'vector'):
            errs.append({'path': f'params[{i}].type', 'code': 'choice', 'message': "type is 'scalar' or 'vector'"})
        if p.dims:
            try:
                parse_dimensions(p.dims)
            except ValidationError as e:
                errs.extend(dict(x, path=f'params[{i}].dims') for x in e.errors)
    if f.result_dims:
        try:
            parse_dimensions(f.result_dims)
        except ValidationError as e:
            errs.extend(dict(x, path='result_dims') for x in e.errors)
    if errs:
        raise ValidationError(errors=errs)
    return f


# ------------------------------------------------------------------ consumers of an output field
def _output_field_consumers(x) -> list:
    """(kind, id, name, slot) of objects that name the expression's OUTPUT FIELD."""
    out = []
    old = _field_name(x)
    from foamflow.base.monitor.monitor import MonitorManager
    for m in MonitorManager.getFunctionObjectMonitors():
        if old in m.fields:
            out.append(('monitor', str(m.monitorBase.uuid), m.monitorBase.name, 'monitor.fields'))
    try:
        from foamflow.base.plot.plot_definition import PlotDefinitionManager
        plots = PlotDefinitionManager.plots()
    except Exception:  # noqa: BLE001 -- no plot store
        plots = []

    def mentions(v):
        if isinstance(v, dict):
            return any(mentions(i) for i in v.values())
        if isinstance(v, (list, tuple)):
            return any(mentions(i) for i in v)
        return isinstance(v, str) and re.search(rf'(^|[^A-Za-z0-9_.]){re.escape(old)}($|[^A-Za-z0-9_])', v)

    for p in plots:
        if mentions(p.options):
            out.append(('plot', str(p.uuid), p.name, 'plot.options'))
    return out


def _slot_name(kind, slot) -> str:
    return {'expressionText': 'expression.dependsOn', 'expressionRefs': f'{kind}.expressionRefs'}.get(slot, slot)


# ------------------------------------------------------------------ runtime helpers (A ops)
def _sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _time_dirs(case_root: Path) -> list:
    out = []
    for d in Path(case_root).iterdir() if Path(case_root).is_dir() else ():
        try:
            v = float(d.name)
        except ValueError:
            continue
        if d.is_dir() and math.isfinite(v):
            out.append((v, d.name))
    return [n for _, n in sorted(out)]


def resolve_time(case_root, time) -> str:
    names = _time_dirs(case_root)
    if not names:
        # FF-0809: an un-reconstructed parallel run has its times under processor0 only
        if _time_dirs(Path(case_root) / 'processor0'):
            raise TimeUnavailableError(
                'the results are decomposed (processor0) and not reconstructed: expressions are evaluated on '
                'the reconstructed case, so reconstruct it (reconstructPar) first', available=[])
        raise TimeUnavailableError('the case has no time directories', available=[])
    if time in (None, 'latest'):
        return names[-1]
    s = str(time)
    if s in names:
        return s
    try:
        v = float(s)
    except ValueError:
        raise TimeUnavailableError(f'no time {time!r}', available=names)
    hits = [n for n in names if math.isclose(float(n), v, rel_tol=0, abs_tol=1e-12 * max(1.0, abs(v)))]
    if len(hits) != 1:
        raise TimeUnavailableError(f'no time {time!r}', available=names)
    return hits[0]


def _components_of(cls: str) -> int:
    """Components of a vol field class (volVectorField 3, volSymmTensorField 6, volTensorField 9)."""
    if 'SymmTensor' in cls:
        return 6
    if 'SphericalTensor' in cls:
        return 1
    if 'Tensor' in cls:
        return 9
    return 3 if 'Vector' in cls else 1


def read_field_values(path: Path, case_root: Path, region: str = ''):
    """(values ndarray, header dims) of a volume field file -- an independent re-read."""
    from foamflow.base.render.particle_io import parseHeader, readFoamBytes, readFoamList
    raw = readFoamBytes(path)
    hdr, _end = parseHeader(raw)
    cls = hdr.get('class', '')
    ncomp = _components_of(cls)              # FF-0815 (5): tensor classes have 6 or 9 components
    expected = None
    if re.search(rb'internalField\s+uniform', raw):
        owner = fieldPath(Path(case_root) / 'constant' / (region or '') / 'polyMesh', 'owner')   # FF-0809
        note = parseHeader(readFoamBytes(owner))[0].get('note', '') if owner is not None else ''
        m = re.search(r'nCells:\s*(\d+)', note)
        expected = int(m.group(1)) if m else 1
    values = readFoamList(path, ncomp=ncomp, expected=expected, raw=raw)
    dm = re.search(rb'dimensions\s*\[([^\]]*)\]', raw)
    dims = parse_dimensions('[' + dm.group(1).decode() + ']') if dm else None
    return values, dims


def _case_field_names(table) -> list:
    """Case-field names a region's table resolves: active fields, species, scalars, standard fields."""
    from foamflow.base.expressions.validation import _STANDARD_FIELDS_DATACLASS
    r = getattr(table, '_field_resolver', None)
    if r is None:
        return []
    names = set(getattr(r, 'active_names', ())) | set(getattr(r, 'active_species', ())) \
        | set(getattr(r, 'user_scalars', ())) | set(_STANDARD_FIELDS_DATACLASS)
    out = []
    for n in sorted(names):
        try:
            if r(n) is not None:
                out.append(n)
        except Exception:  # noqa: BLE001 -- an unresolvable name is not a field symbol
            continue
    return out


def _parallel_env():
    from foamflow.openfoam import parallel
    return parallel.getEnvironment()


async def _run_functions(case_root, name, functions, *, time, region):
    from foamflow.openfoam.post_processing.standalone import runStandalone
    result = await runStandalone(case_root, name, functions, parallel=_parallel_env(), time=time,
                                 region=region or None)
    if not result.ok:
        tail = ''
        if result.logPath and Path(result.logPath).exists():
            tail = Path(result.logPath).read_text(encoding='utf-8', errors='replace')[-4096:]
        if 'wmake' in tail or 'Error compiling' in tail or 'codedFunctionObject' in tail and 'error' in tail:
            raise CompileError(f'the coded function object did not compile: {result.error}',
                               compiler_log_tail=tail, exit_code=result.rc, command='foamPostProcess')
        raise RuntimeExecutionError(f'foamPostProcess failed: {result.error}', exit_code=result.rc,
                                    log_tail=tail, command='foamPostProcess')
    return result


# ------------------------------------------------------------------ the sub-API
class ExpressionsAPI(SubAPI):
    NAME = 'expressions'

    # EXP-01 D
    def grammar(self) -> dict:
        from foamflow.base.expressions.dimensions import UNIT_CONSTANTS
        from foamflow.base.expressions.parser import WHITELIST_FUNCTIONS
        functions = {}
        for fn in sorted(WHITELIST_FUNCTIONS):
            sig = BUILTIN_SIGNATURES[fn]
            functions[fn] = [{'args': list(sig[i]), 'result': sig[i + 1]} for i in range(0, len(sig), 2)]
        users = []
        if self.ctx is not None:
            users = [f.signature() for f in _mgr().FunctionManager.getFunctions()]
        return {'functions': functions,
                'operators': {op: [{'args': list(a), 'result': r} for a, r in sigs]
                              for op, sigs in OPERATOR_SIGNATURES.items()},
                'constants': ['pi'] + sorted(UNIT_CONSTANTS),
                'component_rule': COMPONENT_RULE,
                'user_functions': users}

    # EXP-02 D
    def symbols(self, *, region='', time='latest', context='volume', patch=None) -> dict:
        self._require_case()
        from foamflow.base.expressions.symbols import build_symbol_table
        patch_symbols = None
        if context == 'patch':
            import importlib.util
            if importlib.util.find_spec('foamflow.base.expressions.patch_context') is None:
                raise UnsupportedError('the patch context is provided by the BC package (E10)',
                                       reason='not_registered')
            from foamflow.base.expressions import patch_context
            patch_symbols = (patch_context.patch_symbols(region, patch) if hasattr(patch_context, 'patch_symbols') else patch_context.patch_symbol_entries(region))  # noqa: E501 -- BC exports patch_symbol_entries
        elif context != 'volume':
            raise ValidationError(errors=[{'path': 'context', 'code': 'choice',
                                           'message': "context is 'volume' or 'patch'"}])
        if region:
            from foamflow.coredb import coredb
            if region not in coredb.CoreDB().getRegions():
                raise RegionUnavailableError(f'no region {region!r}', region=region)
        table = build_symbol_table(region or '', context=context, time=time, patch_symbols=patch_symbols)
        # E2 step 2: the table resolves case fields lazily; list them (active ones and the
        # inactive standard fields, each with its `active` flag).
        for name in _case_field_names(table):
            table.lookup(name)
        entries = []
        for name in table.names():
            s = table.lookup(name)
            if s is None:
                continue
            entries.append({'name': s.name, 'kind': s.kind,
                            'type': None if s.ftype is None else s.ftype.name.lower(),
                            'dims': None if s.dims is None else str(s.dims), 'region': s.region,
                            'active': s.active, 'source': s.source,
                            'id': None if s.id is None else str(s.id), 'field_name': s.field_name})
        return {'region': region or '', 'context': context, 'time': time, 'entries': entries,
                'functions': [f.signature() for f in table.functions.values()],
                'errors': {k: str(v) for k, v in table.errors.items()},
                'collisions': [list(c) for c in table.collisions]}

    # EXP-03 G
    def list(self) -> tuple:
        self._require_case()
        graph = _graph()
        return tuple(_record(x, graph) for x in _expressions())

    # EXP-04 G
    def get(self, id) -> ExpressionRecord:
        self._require_case()
        return _record(_find(id))

    # EXP-05 P
    def validate(self, text, *, region='', declared_dimensions='[0 0 0 0 0 0 0]', context='volume',
                 name=None, id=None) -> ValidationReport:
        from foamflow.base.expressions.symbols import build_dependency_graph
        from foamflow.base.expressions.validation import make_field_resolver, validate
        self._require_case()
        if context != 'volume':
            raise UnsupportedError('patch-context validation is BC-04 (setup_options().boundary_expressions)',
                                   reason='not_offered')
        if isinstance(declared_dimensions, (tuple, list)):
            from .expression_output_guards import dimensions_text    # P3-01: no rounding, one rule
            declared_dimensions = dimensions_text(declared_dimensions)
        res = validate(str(text), make_field_resolver(region or ''), str(declared_dimensions),
                       expr_id=id, name=name, region=region or '')
        errors = []
        for obj in res.error_objects:
            mapped = api_error_of(obj)
            if isinstance(mapped, ValidationError):
                errors.extend(mapped.errors)
            elif isinstance(mapped, ResultsApiError):
                errors.append({'path': 'text', 'code': mapped.code, 'message': mapped.message,
                               **{k: v for k, v in mapped.details.items() if k in ('cycle', 'missing')}})
            else:
                errors.append({'path': 'text', 'code': 'invalid', 'message': str(obj)})
        extra = {'result_type': None if res.result_type is None else res.result_type.name.lower(),
                 'inferred_dims': None if res.inferred_dimensions is None else str(res.inferred_dimensions),
                 'referenced': list(res.referenced_fields), 'depends_on': [], 'transitive': [],
                 'topo_order': []}
        table = res.symbol_table
        if res.ok and table is not None:
            dep_ids = [str(table.lookup(n).id) for n in res.referenced_fields
                       if table.lookup(n) is not None and table.lookup(n).kind == 'expression']
            fn_ids = [str(f.uuid) for n, f in table.functions.items() if re.search(rf'\b{re.escape(n)}\s*\(', text)]
            graph = build_dependency_graph(_expressions(), _mgr().FunctionManager.getFunctions())
            names = {i: graph.nodes.get(i, ('', i))[1] for i in graph.nodes}
            extra['depends_on'] = sorted(names.get(i, i) for i in dep_ids + fn_ids)
            closure = graph.closure(dep_ids + fn_ids)
            extra['transitive'] = sorted(names.get(i, i) for i in closure)
            extra['topo_order'] = [names.get(i, i) for i in graph.topo_order(closure)] if closure else []
        return ValidationReport(res.ok, tuple(errors), tuple(res.warnings), extra)

    # EXP-06 T
    def create(self, spec) -> OpReceipt:
        self._guard_mutation('EXP-06')
        cfg = _config_from(spec)
        try:
            with _tx_mapped('text'):
                _mgr().createExpressionChecked(cfg)
        except Exception as exc:  # noqa: BLE001 -- mapped onto the taxonomy
            _raise_mapped(exc)
        return OpReceipt('EXP-06', ObjectRef('expression', str(cfg.uuid)), None, _expr_etag(cfg.uuid),
                         self.ctx.current_generation(), True)

    # EXP-07 T
    def set(self, id, patch, *, if_match=None) -> OpReceipt:
        self._guard_mutation('EXP-07')
        x = _find(id)
        before = _expr_etag(id)
        check_etag(before, if_match)
        patch = dict(patch or {})
        new = _config_from(patch, existing=x)
        renamed = new.name != x.name
        output_moved = _field_name(new) != _field_name(x) and (not renamed or 'field_name' in patch)
        try:
            with _tx_mapped('text'):
                if renamed:
                    _mgr().renameExpression(x.uuid, new.name)
                    cur = _find(id)
                    new.fieldName = new.fieldName if 'field_name' in patch else cur.fieldName
                if output_moved:
                    self._move_output_consumers(x, _field_name(new))
                _mgr().updateExpressionChecked(new)
        except Exception as exc:  # noqa: BLE001
            _raise_mapped(exc)
        return OpReceipt('EXP-07', ObjectRef('expression', str(id)), before, _expr_etag(id),
                         self.ctx.current_generation(), True)

    # EXP-08 T
    def rename(self, id, name, *, if_match=None) -> OpReceipt:
        self._guard_mutation('EXP-08')
        x = _find(id)
        before = _expr_etag(id)
        check_etag(before, if_match)
        renamed = _config_from({'name': name}, existing=x)
        _ensure_consumer_slots()   # AH RF P2-01: every report consumer pins a label-derived field
        try:
            with _tx_mapped('name'):
                # FF-0815 (1): a label-derived output field that a monitor or plot names (by field name, not
                # by id, so renameExpression's D-4 pin does not see them) is pinned first, so the rename
                # cannot move the field from under them
                if _field_name(renamed) != _field_name(x) and _output_field_consumers(x):
                    import copy
                    pinned = copy.deepcopy(x)
                    pinned.fieldName = _field_name(x)
                    _mgr().updateExpressionChecked(pinned)
                _mgr().renameExpression(x.uuid, str(name).strip())
        except Exception as exc:  # noqa: BLE001
            _raise_mapped(exc, 'name')
        return OpReceipt('EXP-08', ObjectRef('expression', str(id)), before, _expr_etag(id),
                         self.ctx.current_generation(), True)

    def _move_output_consumers(self, x, new_field):
        """Update every consumer slot naming the old output field, or refuse (EXP-09)."""
        from foamflow.base.monitor.monitor import MonitorManager
        old = _field_name(x)
        consumers = _output_field_consumers(x)
        blocked = [c for c in consumers if c[0] != 'monitor']
        if blocked:
            raise ReferencedError(f"output field '{old}' is used by slots this API cannot rewrite",
                                  references=[Reference(k, i, n, s) for k, i, n, s in blocked])
        for _k, mid, _n, _s in consumers:
            m = MonitorManager.getFunctionObjectMonitor(mid)
            m.fields = [new_field if f == old else f for f in m.fields]
            MonitorManager.updateFunctionObjectMonitor(m)
        from foamflow.services.results_api._expression_refs import retarget_report_fields
        retarget_report_fields(x.uuid, old, new_field)   # AH RF P2-01: both report stores, by id

    # EXP-09 T
    def rename_output(self, id, field_name, *, if_match=None) -> OpReceipt:
        self._guard_mutation('EXP-09')
        x = _find(id)
        before = _expr_etag(id)
        check_etag(before, if_match)
        new = _config_from({'field_name': field_name}, existing=x)
        if not new.fieldName:
            raise ValidationError(errors=[{'path': 'field_name', 'code': 'required',
                                           'message': 'an output field name is required'}])
        try:
            with _tx_mapped('field_name'):
                self._move_output_consumers(x, _field_name(new))
                _mgr().updateExpressionChecked(new)
        except Exception as exc:  # noqa: BLE001
            _raise_mapped(exc, 'field_name')
        return OpReceipt('EXP-09', ObjectRef('expression', str(id)), before, _expr_etag(id),
                         self.ctx.current_generation(), True)

    # EXP-10 T
    def remove(self, id, *, policy='refuse', purge_outputs=False, if_match=None) -> OpReceipt:
        self._guard_mutation('EXP-10', post_process=bool(purge_outputs))
        x = _find(id)
        before = _expr_etag(id)
        check_etag(before, if_match)
        if policy not in ('refuse', 'detach'):
            raise ValidationError(errors=[{'path': 'policy', 'code': 'choice',
                                           'message': "policy is 'refuse' or 'detach'"}])
        refs = self.references(id)
        if refs and policy == 'refuse':
            raise ReferencedError(f"expression '{x.name}' is referenced", references=refs)
        detachers = _mgr().reference_detachers()
        undetachable = [r for r in refs if r.kind not in detachers]
        if undetachable:
            raise UnsupportedError('no detacher for: ' + ', '.join(f'{r.kind} {r.name} ({r.slot})'
                                                                  for r in undetachable),
                                   reason='not_offered', references=undetachable)
        try:
            with _tx_mapped('text'):
                for r in refs:
                    detachers[r.kind](r.id, str(x.uuid))
                _mgr().removeExpressionChecked(x.uuid)
                if purge_outputs:
                    purged = self._purge_outputs([str(x.uuid)])   # AK FU2: kept files go in the receipt
        except Exception as exc:  # noqa: BLE001
            _raise_mapped(exc)
        return OpReceipt('EXP-10', ObjectRef('expression', str(id)), before, None,
                         self.ctx.current_generation(), True, tuple(f'kept (modified after materialize): {p}' for p in ((purged or {}).get('kept_modified', ()) if purge_outputs else ())))

    def _outputs_path(self) -> Path:
        return Path(self.ctx.case_root).joinpath(*OUTPUTS_RECORD)

    def _read_outputs(self) -> dict:
        import json
        p = self._outputs_path()
        if not p.exists():
            return {'outputs': []}
        try:
            return json.loads(p.read_text(encoding='utf-8'))
        except (OSError, ValueError):
            return {'outputs': []}

    def _purge_outputs(self, ids):
        """Delete the materialized field files of ``ids`` recorded in the outputs record (E9).

        P1-02: a file whose bytes no longer match the recorded ownership hash was
        replaced after Materialize; it is kept, released from the record and listed
        under ``kept_modified`` (returned, and logged)."""
        from .expression_output_guards import owned_output_path, purge_verdict
        record = self._read_outputs()
        keep, times, deleted, kept_modified = [], set(), [], []
        for o in record.get('outputs', []):
            if o.get('expression_id') in ids:
                owned = owned_output_path(self.ctx.case_root, o.get('path', ''))   # FA-A57-4
                if owned is None:                  # outside this case (a copied project): never touched
                    continue
                verdict = purge_verdict(dict(o, path=str(owned)), _sha256)
                if verdict == 'modified':
                    kept_modified.append(dict(o, path=str(owned), reason='modified after materialize; kept'))
                    continue
                owned.unlink(missing_ok=True)
                deleted.append(str(owned))
                times.add(o.get('time'))
            else:
                keep.append(o)
        record['outputs'] = keep
        if kept_modified:
            import logging
            record['kept_modified'] = record.get('kept_modified', []) + kept_modified
            logging.getLogger(__name__).warning('purge kept %d modified file(s): %s', len(kept_modified),
                                                ', '.join(k['path'] for k in kept_modified))
        p = self._outputs_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        write_json_atomic(p, record)
        if times:
            from foamflow.services.results.results_service import ResultsService
            ResultsService.instance().fields_written(sorted(t for t in times if t))
        return {'deleted': deleted, 'kept_modified': [k['path'] for k in kept_modified]}

    # EXP-11 G
    def references(self, id) -> tuple:
        self._require_case()
        x = _find(id)
        refs = [Reference(k, str(i), n, _slot_name(k, s)) for k, i, n, s in _mgr().expressionReferences(x.uuid)]
        refs += [Reference(k, i, n, s) for k, i, n, s in _output_field_consumers(x)
                 if not any(r.kind == k and r.id == i for r in refs)]
        return tuple(refs)

    # EXP-12 P
    def dependency_graph(self, ids=None) -> dict:
        self._require_case()
        graph = _graph()
        wanted = None if ids is None else graph.closure([str(i) for i in ids])
        nodes = {i: {'kind': k, 'name': n} for i, (k, n) in graph.nodes.items()
                 if wanted is None or i in wanted}
        edges = [(c, p) for c, ps in graph.edges.items() for p in sorted(ps) if c in nodes and p in nodes]
        cycles = graph.cycles()
        cyclic = {n for c in cycles for n in c}
        order = graph.topo_order([i for i in nodes if i not in cyclic]) if nodes else []
        return {'nodes': nodes, 'edges': edges, 'topo_order': order, 'cycles': cycles,
                'missing': {k: list(v) for k, v in graph.missing.items() if k in nodes}}

    # EXP-13 P
    def plan(self, ids, *, region='', interval=None, report=False) -> dict:
        self._require_case()
        from foamflow.openfoam.function_objects.expression_resolver import build_expression_function_objects
        ids = [str(i) for i in (ids if isinstance(ids, (list, tuple, set)) else [ids])]
        for i in ids:
            _find(i)
        if interval is not None and (isinstance(interval, bool) or int(interval) != interval or interval < 1):
            raise ValidationError(errors=[{'path': 'interval', 'code': 'interval',
                                           'message': 'interval must be an integer >= 1'}])
        try:
            functions, fields = build_expression_function_objects(ids, fallback_region=region or '',
                                                                  interval=interval, report=report)
        except Exception as exc:  # noqa: BLE001
            mapped = api_error_of(exc)
            if mapped is exc:
                raise ValidationError(errors=[{'path': 'ids', 'code': 'plan_refused', 'message': str(exc)}]) \
                    from exc
            raise mapped from exc
        return {'functions': functions, 'order': list(functions), 'fields': fields}

    # EXP-14 T
    def define_function(self, spec) -> OpReceipt:
        self._guard_mutation('EXP-14')
        f = _function_from(spec)
        try:
            with _tx_mapped('function'):
                _mgr().FunctionManager.defineFunction(f)
        except Exception as exc:  # noqa: BLE001
            _raise_mapped(exc, 'function')
        return OpReceipt('EXP-14', ObjectRef('function', str(f.uuid)), None, _func_etag(f.uuid),
                         self.ctx.current_generation(), True)

    # EXP-15 T
    def set_function(self, id, patch, *, if_match=None) -> OpReceipt:
        self._guard_mutation('EXP-15')
        old = _find_function(id)
        before = _func_etag(id)
        check_etag(before, if_match)
        f = _function_from(dict(patch or {}), existing=old)
        if f.name != old.name and _mgr().FunctionManager.callers(old.uuid):
            raise ReferencedError(f"function '{old.name}' is called by name; rename refused",
                                  references=[Reference(k, '', n, f'{k}.calls')
                                              for k, n in _mgr().FunctionManager.callers(old.uuid)])
        try:
            with _tx_mapped('function'):
                _mgr().FunctionManager.updateFunction(f)
        except Exception as exc:  # noqa: BLE001
            _raise_mapped(exc, 'function')
        return OpReceipt('EXP-15', ObjectRef('function', str(id)), before, _func_etag(id),
                         self.ctx.current_generation(), True)

    # EXP-16 T
    def remove_function(self, id, *, policy='refuse', if_match=None) -> OpReceipt:
        self._guard_mutation('EXP-16')
        f = _find_function(id)
        before = _func_etag(id)
        check_etag(before, if_match)
        if policy != 'refuse':
            raise UnsupportedError('a caller cannot stay valid without its function', reason='not_offered')
        callers = _mgr().FunctionManager.callers(f.uuid) + _mgr().functionSlotConsumers(f.uuid)
        if callers:
            raise ReferencedError(f"function '{f.name}' is called", references=[
                Reference(k, '', n, f'{k}.calls') for k, n in callers])
        try:
            with _tx_mapped('function'):
                _mgr().FunctionManager.removeFunction(f.uuid)
        except Exception as exc:  # noqa: BLE001
            _raise_mapped(exc, 'function')
        return OpReceipt('EXP-16', ObjectRef('function', str(id)), before, None,
                         self.ctx.current_generation(), True)

    # EXP-17 G
    def functions(self) -> tuple:
        self._require_case()
        return tuple(_function_record(f) for f in _mgr().FunctionManager.getFunctions())

    def function(self, id) -> FunctionRecord:
        self._require_case()
        return _function_record(_find_function(id))

    # EXP-18 A
    def evaluate(self, id, *, time='latest', region='', cells=None):
        """Job[FieldArray]: run the coded FO (with its producers) once at ``time`` and re-read the field."""
        ctx = self._guard_job('EXP-18')
        x = _find(id)
        region = region or x.region or ''
        tname = resolve_time(ctx.case_root, time)
        planned = self.plan([str(x.uuid)], region=region)
        field_name = _field_name(x)
        tdir = Path(ctx.case_root) / tname / region if region else Path(ctx.case_root) / tname
        target = tdir / field_name
        cell_idx = None if cells is None else [int(c) for c in cells]

        async def factory(job):
            # P1-03: evaluate is transient (§2.5 ownership) -- it runs in an isolated copy of
            # the case, removed afterwards, so no live field is overwritten and no producer
            # field is left behind, on success, failure and cancellation alike.
            from .expression_output_guards import isolated_case
            with isolated_case(ctx.case_root, tname) as sandbox:
                produced = sandbox / target.relative_to(ctx.case_root)
                produced.unlink(missing_ok=True)        # only this run's output is read, never a copy
                Path(str(produced) + '.gz').unlink(missing_ok=True)
                await _run_functions(sandbox, f'w4eval_{x.uuid.hex[:8]}', planned['functions'],
                                     time=tname, region=region)
                produced = fieldPath(produced.parent, produced.name)   # FF-0809: or .gz
                if produced is None:
                    raise FieldUnavailableError(f'{field_name} was not written at {tname}', field=field_name)
                values, dims = read_field_values(produced, sandbox, region)
                digest = _sha256(produced)
            import numpy as np
            if cell_idx is not None:
                values = values[cell_idx]
            finite = np.isfinite(values) if values.ndim == 1 else np.isfinite(values).all(axis=1)
            return FieldArray(expression_id=str(x.uuid), field_name=field_name, time=tname, region=region,
                              association='cell', values=tuple(map(tuple, values.tolist()))
                              if values.ndim == 2 else tuple(values.tolist()),
                              shape=tuple(values.shape), finite_mask=tuple(bool(b) for b in finite),
                              dimensions=dims, source_file=str(target), sha256=digest,
                              note='' if finite.all() else f'{int((~finite).sum())} non-finite value(s)')

        return start_job('EXP-18', ctx, factory, times=[float(tname)], key=('expression', str(x.uuid)))

    # EXP-19 A
    def materialize(self, ids, *, times='latest'):
        """Job[MaterializationReceipt]: write the expression fields into the time dirs (E9)."""
        ctx = self._guard_job('EXP-19')
        ids = [str(i) for i in (ids if isinstance(ids, (list, tuple, set)) else [ids])]
        xs = [_find(i) for i in ids]
        regions = {x.region or '' for x in xs}
        if len(regions) > 1:
            raise ValidationError(errors=[{'path': 'ids', 'code': 'region_mix',
                                           'message': f'expressions span regions {sorted(regions)}'}])
        region = regions.pop() if regions else ''
        if times == 'all':
            tnames = _time_dirs(ctx.case_root) or [resolve_time(ctx.case_root, 'latest')]   # FF-0809: says why
        else:
            tnames = [resolve_time(ctx.case_root, t)
                      for t in (times if isinstance(times, (list, tuple)) else [times])]
        planned = self.plan(ids, region=region)

        async def factory(job):
            from .expression_output_guards import case_relative_outputs, output_stats, stale_outputs
            before = output_stats((Path(ctx.case_root) / t / region if region else Path(ctx.case_root) / t)
                                  / _field_name(x) for t in tnames for x in xs)
            await _run_functions(ctx.case_root, f'w4mat_{xs[0].uuid.hex[:8]}', planned['functions'],
                                 time=tnames, region=region)
            files, missing = [], []
            for t in tnames:
                tdir = Path(ctx.case_root) / t / region if region else Path(ctx.case_root) / t
                for x in xs:
                    p = fieldPath(tdir, _field_name(x)) or tdir / _field_name(x)   # FF-0809: or .gz
                    if p.exists():
                        files.append({'path': str(p), 'sha256': _sha256(p), 'expression_id': str(x.uuid),
                                      'time': t})
                    else:
                        missing.append(f'{t}/{_field_name(x)}')
            if missing:
                raise FieldUnavailableError('not written: ' + ', '.join(missing), fields=missing)
            stale = stale_outputs(before, [f['path'] for f in files])     # P1-02: fresh output only
            if stale:
                raise FieldUnavailableError('not rewritten by this run (an older file is still in place): '
                                            + ', '.join(stale), fields=stale)
            record = self._read_outputs()
            keyed = {(o['path']): o for o in case_relative_outputs(record.get('outputs', []), ctx.case_root)}
            keyed.update({f['path']: f for f in case_relative_outputs(files, ctx.case_root)})   # FA-A57-4
            record['outputs'] = sorted(keyed.values(), key=lambda o: o['path'])
            p = self._outputs_path()
            p.parent.mkdir(parents=True, exist_ok=True)
            write_json_atomic(p, record)
            from foamflow.services.results.results_service import ResultsService
            service = ResultsService.instance()
            _fields_written_by(job, service, tnames)   # P-RMEX-12: its own write does not stale it
            return MaterializationReceipt(ids=tuple(ids), times=tuple(tnames), files=tuple(files),
                                          generation=service.generation, record=str(p))

        return start_job('EXP-19', ctx, factory, times=[float(t) for t in tnames],
                         key=('expression', tuple(sorted(ids))))

    # declared extras
    def register_reference_slot(self, owner_kind, fn, *, detacher=None) -> None:
        """Register a consumer slot ``fn(expression) -> [(kind, id, name, slot)]`` (PLOT/GFX/BC)."""
        if not callable(fn) or (detacher is not None and not callable(detacher)):
            raise ValidationError(errors=[{'path': 'fn', 'code': 'type', 'message': 'fn must be callable'}])
        _mgr().register_reference_slot(str(owner_kind), fn)
        if detacher is not None:
            _mgr().register_reference_detacher(str(owner_kind), detacher)

    def detach_slot(self, owner_kind, owner_id, expression_id) -> OpReceipt:
        """Remove one consumer's reference to an expression through its registered detacher."""
        self._guard_mutation('EXP-10')
        detachers = _mgr().reference_detachers()
        if owner_kind not in detachers:
            raise UnsupportedError(f'no detacher registered for {owner_kind!r}', reason='not_offered')
        x = _find(expression_id)
        if not any(r.kind == owner_kind and r.id == str(owner_id) for r in self.references(x.uuid)):
            raise NotFoundError(f'{owner_kind} {owner_id} does not reference expression {expression_id}')
        with transaction():
            detachers[owner_kind](str(owner_id), str(x.uuid))
        return OpReceipt('EXP-10', ObjectRef(owner_kind, str(owner_id)), None, None,
                         self.ctx.current_generation(), True)


SUBAPI = ExpressionsAPI


# ------------------------------------------------------------------ A4 finding P-RMEX-11 (post-processing writes)
# The coded expression FO stores its field with AUTO_WRITE and relies on the
# registry writing it at a write time (correct inside a solver run).  Under
# foamPostProcess -solver there is no runTime.write(): every function object's
# write() is called, then the mesh registry is cleared, so materialize/evaluate
# ran, compiled, exited 0 and wrote NOTHING (measured on CAR-W4-CAVITY-MT).
# For the standalone run only, codeWrite now writes the field explicitly when
# functionObject::postProcess is set; the solver-run controlDict is unchanged.
_POST_PROCESS_WRITE = '''
        if (Foam::functionObject::postProcess)
        {{
            // foamPostProcess has no runTime.write(): write the field here (W4 P-RMEX-11)
            mesh().lookupObject<Foam::regIOobject>("{field}").write();
        }}
'''


def _post_process_writes(functions: dict) -> dict:
    from PyFoam.Basics.DataStructures import Unparsed
    out = {}
    for name, fo in functions.items():
        fname = fo.get('_generated_field') if isinstance(fo, dict) else None
        if fo.get('type') == 'coded' and fname and 'codeWrite' in fo:
            code = str(getattr(fo['codeWrite'], 'data', fo['codeWrite']))
            cut = code.rstrip().rfind('#}')
            fo = dict(fo, codeWrite=Unparsed(code[:cut] + _POST_PROCESS_WRITE.format(field=fname) + '    ' + code[cut:]))
        out[name] = fo
    return out


_run_functions_registry_write = _run_functions


async def _run_functions(case_root, name, functions, *, time, region):  # noqa: F811
    return await _run_functions_registry_write(case_root, name, _post_process_writes(functions), time=time,
                                               region=region)


# ------------------------------------------------------------------ A4 finding P-RMEX-12 (materialize staled itself)
# materialize announces the fields it wrote (fields_written -> generation + 1,
# scope TIMES of exactly the times the job read), so its own staleness check
# then refused its own result (StaleResultError, measured on CAR-W4-CAVITY-MT).
# The job is re-based onto the generation of its own emit -- but only when the
# generation had not moved before that emit: a foreign change during the run
# still stales the result.
def _fields_written_by(job, service, tnames):
    before = service.generation
    service.fields_written(tnames)
    if job is not None and job.started_generation == before:
        job.started_generation = service.generation


# ------------------------------------------------------------------ A4 finding P-RMEX-14 (failure classification)
# Every log of a coded-FO run contains "wmake" (the library is always built), so
# any failure -- a v13 floating-point trap in sqrt/log of a negative value, a
# missing field, a missing producer -- was raised as CompileError "the coded
# function object did not compile: None" although the code had compiled.  Only
# a failed wmake (or a compiler "error:" line) is a compile failure now; any
# other failure is a RuntimeExecutionError naming what v13 reported.
_COMPILER_ERROR = re.compile(r'^\S+:\d+(?::\d+)?: (?:fatal )?error:', re.MULTILINE)   # gcc diagnostics
_FPE = re.compile(r'sigFpe::sigHandler|Floating point exception')


def _failure_of(result, tail: str):
    """The typed API error for a failed standalone run (P-RMEX-14)."""
    if 'Failed wmake' in tail or 'Error compiling' in tail or _COMPILER_ERROR.search(tail):
        return CompileError(f'the coded function object did not compile: {result.error or "wmake failed"}',
                            compiler_log_tail=tail, exit_code=result.rc, command='foamPostProcess')
    if _FPE.search(tail):
        what = ('a floating point exception was trapped (v13 FOAM_SIGFPE): an argument left the domain of a '
                'function, e.g. sqrt or log of a negative value or a division by zero; no field was written')
    elif result.error:
        what = result.error
    else:
        last = [ln.strip() for ln in tail.splitlines() if ln.strip()]
        what = ('the process ended without a FOAM FATAL message (exit code '
                f'{result.rc}; a trapped signal is the usual cause) after: {last[-1] if last else "no output"}')
    return RuntimeExecutionError(f'foamPostProcess failed at run time: {what}', exit_code=result.rc,
                                 log_tail=tail, command='foamPostProcess')


# ------------------------------------------------------------------ A4 finding P-RMEX-16 (frozen-flow cases)
# A project with /general/solverWrapper 'functions' (frozen-flow scalar
# transport, Test 5) writes `solver functions; subSolver <module>;`: the flow
# fields exist only at the start time.  Post-processing always ran
# `foamPostProcess -solver <module>`, which constructs the flow solver and reads
# p/U at the selected time, so materialize failed at every later time ("cannot
# find file .../0.0005/p", measured on CAR-W4-UDS-PITZ).  For such a case the
# expression run loads exactly the fields its function objects read (-fields)
# and constructs no solver -- the case's own `solver functions` semantics.
def _frozen_flow() -> bool:
    try:
        from foamflow.coredb import coredb as _coredb
        db = _coredb.CoreDB()
        return db.exists('/general/solverWrapper') and db.getValue('/general/solverWrapper') == 'functions'
    except Exception:  # noqa: BLE001 -- no project loaded: the ordinary path
        return False


def _fields_read_by(functions: dict) -> list:
    produced = {fo.get('_generated_field') for fo in functions.values() if isinstance(fo, dict)}
    out = []
    for fo in functions.values():
        code = str(getattr(fo.get('codeFields'), 'data', fo.get('codeFields') or ''))
        for name in re.findall(r'"([^"]+)"', code):
            if name not in produced and name not in out:
                out.append(name)
    return out


async def _run_frozen_flow(case_root, name, functions, *, time, region):
    from foamflow.openfoam.post_processing.standalone import runStandaloneWithoutSolver
    return await runStandaloneWithoutSolver(case_root, name, functions, parallel=_parallel_env(), time=time,
                                            region=region or None, fields=_fields_read_by(functions))


async def _run_functions_registry_write(case_root, name, functions, *, time, region):  # noqa: F811
    """The standalone run of the (post-processing-writing) expression FOs, failures typed (P-RMEX-14/16)."""
    if _frozen_flow():
        result = await _run_frozen_flow(case_root, name, functions, time=time, region=region)
    else:
        from foamflow.openfoam.post_processing.standalone import runStandalone
        result = await runStandalone(case_root, name, functions, parallel=_parallel_env(), time=time,
                                     region=region or None)
    if not result.ok:
        tail = ''
        if result.logPath and Path(result.logPath).exists():
            tail = Path(result.logPath).read_text(encoding='utf-8', errors='replace')[-4096:]
        raise _failure_of(result, tail)
    return result


# ------------------------------------------------------------------ W4 BC hook (P-BC-3)
# A slot may also register a notifier, called by EXP-07 update and EXP-08 rename
# with the slot's consumers inside the transaction (an exception refuses the
# edit), so a boundary binding re-plans when the expression it reads changes.
_register_reference_slot_base = ExpressionsAPI.register_reference_slot


def _register_reference_slot(self, owner_kind, fn, *, detacher=None, notifier=None) -> None:
    """Register a consumer slot ``fn(expression) -> [(kind, id, name, slot)]`` (PLOT/GFX/BC).

    ``notifier(event, expression, consumers, **info)`` is called on 'updated'
    (EXP-07) and 'renamed' (EXP-08, ``old_name``) while the slot has consumers.
    """
    if notifier is not None and not callable(notifier):
        raise ValidationError(errors=[{'path': 'notifier', 'code': 'type', 'message': 'notifier must be callable'}])
    _register_reference_slot_base(self, owner_kind, fn, detacher=detacher)
    if notifier is not None:
        _mgr().register_reference_notifier(str(owner_kind), notifier)


ExpressionsAPI.register_reference_slot = _register_reference_slot


# ------------------------------------------------------------------ W4 REP Phase F (P-RMEX-26/28)
# EXP-13 ``plan`` returns an ExpressionPlan: the same dict as before (functions,
# order, fields) that also answers ``.functions`` / ``.fields`` / ``.order``, the
# shape REP's planner consumes (_quantity._closureParts).  Unknown ids are
# refused all at once, by id (P-RMEX-27), not one at a time.
class ExpressionPlan(dict):
    """EXP-13 result: ``functions`` (producers first), ``order``, ``fields``."""

    @property
    def functions(self) -> dict:
        return self['functions']

    @property
    def fields(self) -> list:
        return self['fields']

    @property
    def order(self) -> list:
        return self['order']


_plan_as_dict = ExpressionsAPI.plan


def _plan(self, ids, *, region='', interval=None, report=False) -> ExpressionPlan:
    self._require_case()
    from foamflow.openfoam.function_objects.expression_resolver import expressions_by_uuid
    wanted = [str(i) for i in (ids if isinstance(ids, (list, tuple, set)) else [ids])]
    unknown = expressions_by_uuid(wanted).unknown
    if unknown:
        raise NotFoundError('No expression with id {} (deleted, or not an expression id)'.format(
            ', '.join(unknown)))
    return ExpressionPlan(_plan_as_dict(self, ids, region=region, interval=interval, report=report))


_plan.__doc__ = _plan_as_dict.__doc__
ExpressionsAPI.plan = _plan

# A host module-level ``register_reference_slot`` for the sub-APIs that keep
# their consumer slots by expression id (REP's reports.register_reference_slots
# calls ``register('report', refs, detach=detach)`` at import): ``fn(expression_id)
# -> [Reference]`` is adapted into the store's ``fn(expression) -> [(kind, id,
# name, slot)]`` slot, so EXP-10 remove/references and the GUI delete consult it.
# REP's ``detach`` removes the ref from EVERY report; the store's detacher is per
# owner, so the 'report' detacher edits only the one report named.
CONSUMER_SLOT_MODULES = ('foamflow.services.results_api.reports',)


def _ensure_consumer_slots() -> None:
    """Import the sub-APIs that register consumer slots at import (REP)."""
    import importlib
    for module in CONSUMER_SLOT_MODULES:
        try:
            importlib.import_module(module)
        except ImportError:
            continue


def _detach_report_ref(owner_id, expression_id) -> None:
    # AH RF P2-01: either report store; the output field goes with the id.
    from foamflow.services.results_api._expression_refs import detach_report
    detach_report(owner_id, expression_id)


def register_reference_slot(owner_kind, fn, *, detach=None) -> None:
    """Register ``fn(expression_id) -> [Reference]`` as the ``owner_kind`` consumer slot."""
    if not callable(fn) or (detach is not None and not callable(detach)):
        raise ValidationError(errors=[{'path': 'fn', 'code': 'type', 'message': 'fn must be callable'}])

    def slot(expression):
        return [(r.kind, str(r.id), r.name, r.slot) for r in fn(str(expression.uuid))]

    slot.__wrapped__ = fn
    _mgr().register_reference_slot(str(owner_kind), slot)
    if str(owner_kind) == 'report':
        _mgr().register_reference_detacher('report', _detach_report_ref)
    elif detach is not None:
        _mgr().register_reference_detacher(str(owner_kind), lambda _owner, eid: detach(eid))


_references_of_registered_slots = ExpressionsAPI.references


def _references(self, id) -> tuple:
    _ensure_consumer_slots()
    return _references_of_registered_slots(self, id)


_references.__doc__ = _references_of_registered_slots.__doc__
ExpressionsAPI.references = _references

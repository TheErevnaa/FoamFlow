# -*- coding: utf-8 -*-
"""Sub-API base class, guard order and the registration mechanism.

Registration (append-only, no package edits another's module): the frozen op
table (``_ops.OP_TABLE``) names the module that hosts each sub-API.  A package
registers its sub-API by defining, in its own module, a class derived from
:class:`SubAPI` and binding it to the module-level name ``SUBAPI``::

    # foamflow/services/results_api/reports.py   (owner REP)
    class ReportsAPI(SubAPI):
        ...
    SUBAPI = ReportsAPI

A module that does not exist, or exists without ``SUBAPI``, is "not yet
registered": ``facade.results().reports`` raises
``UnsupportedError(reason='not_registered')`` and the stub guard skips it.
Once registered, the guard holds the class to the full op table.

Guard order (§2.2), shared by every T and A op:
1. ``ctx`` current, else ``NoCaseError`` / ``StaleContextError``;
2. busy: workflow lock, solver running (D-1, for ops that start foamPostProcess
   or write time directories), same-object job running;
3-6 are the op's own (validation, references, resolution, then the write).
"""
from __future__ import annotations

import importlib
import importlib.util
import threading
from pathlib import Path
from typing import Optional

from . import _ops
from .errors import BusyError, NoCaseError, UnsupportedError
from .types import ApiContext


# --------------------------------------------------------------------- busy probes
def _facade_instance():
    """The facade singleton if one exists -- never constructed here (it owns
    the CaseManager; a headless API caller must not create one)."""
    import sys
    mod = sys.modules.get('foamflow.services.workflow_api_facade')
    if mod is None:
        return None
    return getattr(mod.WorkflowAPIFacade, '_instance', None)


def workflow_busy() -> bool:
    facade = _facade_instance()
    if facade is not None:
        return bool(facade.is_workflow_busy)
    # FF-0251: importing the state service loads QtGui (project -> graphics); read it only
    # when something already imported it -- if nothing did, nothing can have locked it.
    import sys
    service = getattr(sys.modules.get('foamflow.services.workflow_state_service'), 'WorkflowStateService', None)
    try:
        return bool(service.is_locked()) if service is not None else False
    except Exception:
        return False


def _running_case_root(facade) -> Optional[Path]:
    """Root of the case the CaseManager's current case runs in, or None if
    it cannot be determined."""
    try:
        path = facade._case_manager._currentCase.path
    except Exception:
        return None
    return Path(path) if path else None


def solver_running(ctx: Optional[ApiContext] = None) -> bool:
    """D-1 shared probe: True when a solver runs on ``ctx``'s case.

    With ``ctx=None`` any running solver counts.  When the running case's root
    cannot be determined the answer is True (refusing is the safe side: a
    foamPostProcess writing into time directories the solver is writing would
    race it).  A solver running on another case does not refuse.
    """
    facade = _facade_instance()
    if facade is None:
        return False
    try:
        running = bool(facade.is_solver_running())
    except Exception:
        return True
    if not running or ctx is None:
        return running
    root = _running_case_root(facade)
    if root is None:
        return True
    return _same_root(root, ctx.case_root)


def _same_root(a, b) -> bool:
    try:
        return Path(a).resolve() == Path(b).resolve()
    except OSError:
        return str(a) == str(b)


def refuse_if_solver_running(ctx: Optional[ApiContext], op_id: str = '') -> None:
    """D-1 (ruled 2026-10-24): a foamPostProcess-based compute, or any op that
    writes into time directories, refuses while the solver runs on the case."""
    if solver_running(ctx):
        raise BusyError(f'{op_id or "this operation"} refused: the solver is running on this case',
                        reason='solver_running', op_id=op_id)


def refuse_if_workflow_busy(op_id: str = '') -> None:
    if workflow_busy():
        raise BusyError(f'{op_id or "this operation"} refused: a workflow operation is running',
                        reason='workflow', op_id=op_id)


# --------------------------------------------------------------------- base class
class SubAPI:
    """Base of every sub-API object.  ``self.api`` is the aggregator,
    ``self.ctx`` its :class:`ApiContext` (None when no case was open at bind)."""

    FACADE = _ops.RESULTS
    NAME = ''

    def __init__(self, api):
        self.api = api

    @property
    def ctx(self) -> Optional[ApiContext]:
        return self.api.ctx

    # guard step 1
    def _require_case(self) -> ApiContext:
        ctx = self.api.ctx
        if ctx is None:
            raise NoCaseError('no case was open when this API was bound -- rebind()')
        ctx.require_current()
        return ctx

    # guard steps 1-2 for a T op
    def _guard_mutation(self, op_id: str, *, post_process: bool = False) -> ApiContext:
        ctx = self._require_case()
        refuse_if_workflow_busy(op_id)
        if post_process:
            refuse_if_solver_running(ctx, op_id)
        return ctx

    # guard steps 1-2 for an A op
    def _guard_job(self, op_id: str, *, post_process: bool = True) -> ApiContext:
        return self._guard_mutation(op_id, post_process=post_process)


# --------------------------------------------------------------------- registry
class _Registry:
    """Resolves sub-API classes from the op table; tests may override one."""

    def __init__(self):
        self._lock = threading.Lock()
        self._overrides: dict = {}

    def override(self, facade: str, name: str, cls) -> None:
        """Test/negative-control hook; ``cls=None`` removes the override."""
        with self._lock:
            if cls is None:
                self._overrides.pop((facade, name), None)
            else:
                self._overrides[(facade, name)] = cls

    def lookup(self, facade: str, name: str):
        """The registered class, or None when not yet registered."""
        if name not in _ops.OP_TABLE.get(facade, {}):
            return None
        with self._lock:
            if (facade, name) in self._overrides:
                return self._overrides[(facade, name)]
        module = _ops.OP_TABLE[facade][name]['module']
        if importlib.util.find_spec(module) is None:
            return None
        return getattr(importlib.import_module(module), 'SUBAPI', None)

    def registered(self, facade: str) -> dict:
        out = {}
        for name in _ops.OP_TABLE[facade]:
            cls = self.lookup(facade, name)
            if cls is not None:
                out[name] = cls
        return out


_registry: Optional[_Registry] = None


def registry() -> _Registry:
    global _registry
    if _registry is None:
        _registry = _Registry()
    return _registry


class OptionsAPI:
    """Aggregator base: attribute access instantiates the registered sub-API."""

    FACADE = _ops.RESULTS

    def __init__(self, ctx: Optional[ApiContext]):
        self.ctx = ctx
        self._subs: dict = {}

    @classmethod
    def bind(cls):
        try:
            ctx = ApiContext.bind()
        except NoCaseError:
            ctx = None
        return cls(ctx)

    def rebind(self):
        """A new aggregator bound to the case open now (never auto-recovered)."""
        return type(self).bind()

    def subapi_names(self) -> tuple:
        return tuple(_ops.OP_TABLE[self.FACADE])

    def registered(self) -> tuple:
        return tuple(registry().registered(self.FACADE))

    def __getattr__(self, name: str):
        if name.startswith('_') or name not in _ops.OP_TABLE.get(self.FACADE, {}):
            raise AttributeError(name)
        subs = self.__dict__.setdefault('_subs', {})
        if name not in subs:
            cls = registry().lookup(self.FACADE, name)
            if cls is None:
                owner = _ops.OP_TABLE[self.FACADE][name]['owner']
                raise UnsupportedError(f'{self.FACADE}().{name} is not registered yet (owner {owner})',
                                       reason='not_registered', subapi=name, owner=owner)
            subs[name] = cls(self)
        return subs[name]

    def __repr__(self) -> str:
        return f'{type(self).__name__}(ctx={self.ctx!r})'

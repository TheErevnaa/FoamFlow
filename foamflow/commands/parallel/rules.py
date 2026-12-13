# -*- coding: utf-8 -*-
"""Rules of the family ``parallel``: Parallel > Environment (stream S5, work
package S5-6 part B3).

The dialog (``widgets/parallel/parallel_environment_dialog.py``) reads its
widgets into the number of processes and a decomposition dict; the window's
apply slot (``MainWindow._updateParallelEnvironment``) then stores both and, when
the case is already generated, refreshes the local MPI workspace. The same two
steps, as functions of plain values:

* ``decomposition(values)``: the dialog's reading and its refusals (same
  sentences), from ``{np, method, divisions, order, seed, levels, structured,
  constraints}``;
* ``apply(np, decomposition)``: the window's apply, returning what it did
  (``kind``: ``applied``, ``applied_not_generated`` or ``not_applied``) instead
  of showing it. A failed apply puts the previous settings, decomposeParDict and
  the workflow metadata back, as before.
"""
from __future__ import annotations

import importlib
from pathlib import Path

_FACADE = 'foamflow.services.workflow_api_facade'   # loaded at call time, as commands/adapters/workflow.py does

METHODS = ('scotch', 'simple', 'hierarchical', 'random', 'none', 'multiLevel', 'structured')  # FF-H1357: no metis; the stock v13 runtime has only lib/dummy/libmetisDecomp.so (etc/bashrc:107 METIS_TYPE=none, dummyMetis.C FatalError)
NESTED_METHODS = ('scotch', 'simple', 'hierarchical', 'random', 'none')
_BAD_NAME_CHARS = '(){}";\''
_REGEX_CHARS = '*?.|[]+^$'


class ParallelInputError(ValueError):
    """A value the dialog refuses; ``str`` is the dialog's sentence. ``code`` is the published
    field code (FF-0741), ``reason`` the dialog's own word, ``extra`` the code's details."""

    def __init__(self, text: str, field: str = '', reason: str = 'invalid_value', code: str = 'schema_refused',
                 **extra):
        super().__init__(text)
        self.field = field
        self.reason = reason
        self.code = code
        self.extra = extra


def _words(text) -> list:
    if isinstance(text, (list, tuple)):
        return [str(t).strip() for t in text if str(t).strip()]
    return str(text or '').replace(',', ' ').split()


def _divisions_text(text) -> str:
    if isinstance(text, (list, tuple)):
        text = ' '.join(str(t) for t in text)
    return ' '.join(str(text or '').replace('(', ' ').replace(')', ' ').split())


def process_count(np) -> int:
    """The dialog's number of processes: 1 is serial; local MPI needs 2 or more."""
    try:
        n = int(np)
    except (TypeError, ValueError):
        raise ParallelInputError('Enter a valid number of MPI processes.', 'np', code='not_an_integer') from None
    if isinstance(np, bool) or n < 1:
        raise ParallelInputError('Enter a valid number of MPI processes.', 'np', code='out_of_range')
    return n


def constraint_names(names, label: str) -> list:
    """Patch or face-zone names: an unquoted word is a literal name, a word with a
    regular-expression character becomes a quoted wordRe (the dialog's rule)."""
    out = []
    for name in _words(names):
        if any(c in name for c in _BAD_NAME_CHARS):
            raise ParallelInputError(
                'Enter {0} names separated by spaces; "{1}" is not a name.'.format(label, name),
                'constraints')
        out.append(f'"{name}"' if any(c in name for c in _REGEX_CHARS) else name)
    return out


def _level(level: dict) -> dict:
    method = level.get('method') or 'scotch'
    if method not in NESTED_METHODS:
        raise ParallelInputError(f'{method} is not a method of a level ({", ".join(NESTED_METHODS)}).', 'levels',
                                 code='not_a_choice')
    out = {'method': method, 'n': str(level.get('n', '') or '').strip()}
    if method in ('simple', 'hierarchical'):
        out['divisions'] = _divisions_text(level.get('divisions', ''))
    if method == 'hierarchical':
        out['order'] = str(level.get('order', '') or '').strip() or 'xyz'
    return out


def _extra(method: str, values: dict) -> dict:
    extra = {}
    seed = str(values.get('seed', '') or '').strip()
    if method == 'random' and seed:
        if not seed.isdigit() or int(seed) > 2147483647:
            raise ParallelInputError('The seed is a whole number from 0 to 2147483647.', 'seed',
                                     code='out_of_range' if seed.isdigit() else 'not_an_integer')
        extra['seed'] = seed
    if method == 'multiLevel':
        levels = values.get('levels')
        if levels is None:
            levels = [{'method': 'scotch'}, {'method': 'scotch'}]   # the dialog's two starting rows
        extra['levels'] = [_level(dict(level or {})) for level in levels]
    if method == 'structured':
        given = dict(values.get('structured') or {})
        nested = given.get('method') or 'scotch'
        if nested not in NESTED_METHODS:
            raise ParallelInputError(f'{nested} is not a method of structured ({", ".join(NESTED_METHODS)}).',
                                     'structured', code='not_a_choice')
        structured = {'patches': _words(given.get('patches', '')), 'method': nested}
        if nested in ('simple', 'hierarchical'):
            structured['divisions'] = _divisions_text(given.get('divisions', ''))
        if nested == 'hierarchical':
            structured['order'] = str(given.get('order', '') or '').strip() or 'xyz'
        extra['structured'] = structured
    given = dict(values.get('constraints') or {})
    constraints = {}
    if given.get('preserveBaffles'):
        constraints['preserveBaffles'] = True
    if given.get('refinementHistory'):
        constraints['refinementHistory'] = True
    for key, label in (('preservePatches', 'patch'), ('preserveFaceZones', 'face zone')):
        names = constraint_names(given.get(key, ''), label)
        if names:
            constraints[key] = names
    if constraints:
        extra['constraints'] = constraints
    return extra


def decomposition(values: dict) -> dict:
    """``{'np': n, 'decomposition': {...}}`` as the dialog reads it, or
    ``ParallelInputError`` with the dialog's sentence."""
    from foamflow_core.openfoam.dictionary.decomposePar_dict import (parseDivisions, isValidOrder,
                                                                      DecomposeParDict)
    values = dict(values or {})
    n = process_count(values.get('np'))
    method = values.get('method') or 'scotch'
    if method not in METHODS:
        raise ParallelInputError(f'{method} is not a decomposition method ({", ".join(METHODS)}).', 'method',
                                 code='not_a_choice')
    if n <= 1:
        return {'np': n, 'decomposition': {'method': 'scotch', 'n': '', 'order': 'xyz'}}
    extra = _extra(method, values)
    if method in ('multiLevel', 'structured'):
        try:
            DecomposeParDict(None, numCores=n, method=method,
                             levels=extra.get('levels'), structured=extra.get('structured'))
        except ValueError as error:
            raise ParallelInputError(str(error), 'levels' if method == 'multiLevel' else 'structured') from None
        return {'np': n, 'decomposition': {'method': method, 'n': '', 'order': 'xyz', 'extra': extra}}
    if method in ('scotch', 'none', 'random'):
        return {'np': n, 'decomposition': {'method': method, 'n': '', 'order': 'xyz',
                                           **({'extra': extra} if extra else {})}}
    divisions = parseDivisions(_divisions_text(values.get('divisions', '')))
    if divisions is None:
        raise ParallelInputError('Enter three positive integer divisions (nx ny nz).', 'divisions')
    if divisions[0] * divisions[1] * divisions[2] != n:
        raise ParallelInputError(
            'The divisions must multiply to the number of MPI processes ({0}).'.format(n), 'divisions',
            code='cross_field', rule='divisions_product', fields=['divisions', 'np'])
    order = str(values.get('order', '') or '').strip() or 'xyz'
    if method == 'hierarchical' and not isValidOrder(order):
        raise ParallelInputError('The order must be a permutation of xyz.', 'order', code='not_a_choice')
    return {'np': n, 'decomposition': {'method': method, 'n': ' '.join(str(d) for d in divisions),
                                       'order': order, **({'extra': extra} if extra else {})}}


def current() -> dict:
    """The stored settings: number of processes and decomposition."""
    from foamflow.openfoam import parallel
    n = int(parallel.getEnvironment().np())
    return {'np': n, 'mode': 'local_mpi' if n > 1 else 'serial',
            'decomposition': dict(parallel.getDecomposition())}


def environment(np: int):
    """A local-machine ParallelEnvironment for ``np`` processes (the dialog's Apply)."""
    from foamflow_core.mpi import ParallelEnvironment, ParallelType
    return ParallelEnvironment(int(np), ParallelType.LOCAL_MACHINE, '')


# ---- the apply (the window's slot) -------------------------------------------------------------

def caseFieldsGenerated(root) -> bool:
    """True once Generate has written the case: system/controlDict plus an
    initial time directory holding at least one file."""
    from foamflow.openfoam.parallel_workspace import time_directories
    if not root:
        return False
    root = Path(root)
    if not (root / 'system' / 'controlDict').is_file():
        return False
    return any(any(path.is_file() for path in timeDir.rglob('*'))
               for timeDir in time_directories(root))


def snapshotDecomposeParDicts(root) -> dict:
    if not root or not (Path(root) / 'system').is_dir():
        return {}
    return {path: path.read_bytes()
            for path in (Path(root) / 'system').rglob('decomposeParDict') if path.is_file()}


def restoreDecomposeParDicts(root, snapshot: dict):
    """LWB-131: a failed Apply leaves decomposeParDict as it was before."""
    if not root or not (Path(root) / 'system').is_dir():
        return
    for path in (Path(root) / 'system').rglob('decomposeParDict'):
        if path not in snapshot and path.is_file():
            path.unlink()
    from foamflow.openfoam.hybrid_init_guard import replaceBytes   # FA-A61-8
    for path, content in snapshot.items():
        replaceBytes(path, content)


async def apply(environment, decomposition: dict, label=None) -> dict:
    """Store the settings and prepare the local MPI workspace (the window's
    apply, LWB-131): before Generate there are no initial fields to decompose,
    so the settings are kept and the solver launch prepares the workspace; a
    failed apply restores the previous settings, decomposeParDict and the
    workflow metadata. ``label(text)`` is told the refresh stage.

    Returns ``{'kind': applied | applied_not_generated | not_applied, 'error': text}``."""
    from foamflow.openfoam import parallel
    from foamflow.openfoam.file_system import FileSystem
    from foamflow.services.parallel_workspace_service import ParallelWorkspaceService
    from foamflow.services.workflow_state_service import WorkflowStateService
    facade = importlib.import_module(_FACADE).WorkflowAPIFacade   # the window's facade (not imported by name)
    numCores = environment.np()
    oldEnvironment = parallel.getEnvironment()
    oldDecomposition = parallel.getDecomposition()
    oldMetadata = WorkflowStateService.load_metadata()
    caseRoot = FileSystem.caseRoot()
    decomposeSnapshot = snapshotDecomposeParDicts(caseRoot)
    try:
        parallel.setEnvironment(environment)
        parallel.setDecomposition(decomposition['method'], decomposition['n'], decomposition['order'],
                                  decomposition.get('extra'))
        ParallelWorkspaceService.invalidate(
            f'Local MPI process count changed from {oldEnvironment.np()} to {numCores}.'
        )
        if facade.instance().has_poly_mesh() and numCores > 1:
            if not caseFieldsGenerated(caseRoot):
                return {'kind': 'applied_not_generated', 'error': ''}
            if label is not None:
                label('Preparing and verifying local MPI workspace')
            result = await ParallelWorkspaceService.refresh()
            if not result.success:
                raise RuntimeError(result.message)
        return {'kind': 'applied', 'error': ''}
    except Exception as exc:
        # Keep the previous verified configuration active when applying a
        # replacement fails.  Redistribution itself performs data rollback.
        import logging
        logging.getLogger(__name__).warning('Parallel environment apply failed: %s', exc, exc_info=True)
        parallel.setEnvironment(oldEnvironment)
        parallel.setDecomposition(oldDecomposition['method'], oldDecomposition['n'],
                                  oldDecomposition['order'], oldDecomposition.get('extra'))
        restoreDecomposeParDicts(caseRoot, decomposeSnapshot)
        WorkflowStateService.save_metadata(oldMetadata)
        WorkflowStateService.write_state_trace()
        return {'kind': 'not_applied', 'error': str(exc)}


# --------------------------------------------------------------------------- #
# Core limit (max_cores): more processes than the limit are refused with who set it, in the dialog's
# Apply and in the operations alike; get reports the limit beside the number in use. Tail overrides.
# --------------------------------------------------------------------------- #
_processCountAny = process_count
_currentSettings = current
_applyAny = apply


def process_count(np) -> int:  # noqa: F811
    from foamflow.coredb.app_settings import coreLimitRefusal
    n = _processCountAny(np)
    refusal = coreLimitRefusal(n)
    if refusal:
        raise ParallelInputError(refusal, 'np', code='out_of_range')
    return n


process_count.__doc__ = _processCountAny.__doc__


def current() -> dict:  # noqa: F811
    """The settings in use: number of processes (the project's, at most the core limit) and decomposition."""
    from foamflow.coredb.app_settings import AppSettings, coreLimitLabel
    from foamflow.coredb.project import Project
    out = _currentSettings()
    out.update(project_np=int(getattr(Project.instance(), 'storedNp', out['np'])),
               max_cores=AppSettings.getMaxCores(), max_cores_note=coreLimitLabel())
    return out


async def apply(environment, decomposition: dict, label=None) -> dict:  # noqa: F811
    from foamflow.coredb.project import Project
    project = Project.instance()
    before = getattr(project, 'storedNp', None)
    outcome = await _applyAny(environment, decomposition, label=label)
    if outcome['kind'] == 'not_applied' and before is not None and project.storedNp != before:
        # the previous settings come back whole: the project's number, not the one the limit allows
        from foamflow_core.mpi import ParallelEnvironment, ParallelType
        project.setParallelEnvironment(ParallelEnvironment(before, ParallelType.LOCAL_MACHINE, ''))
    return outcome


apply.__doc__ = _applyAny.__doc__
apply.__wrapped__ = _applyAny

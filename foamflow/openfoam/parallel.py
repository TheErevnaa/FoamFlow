#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow_core.mpi import ParallelType, ParallelEnvironment, normalize_parallel_type

from foamflow.coredb.project import Project


def getNP() -> int:
    numCoresStr = Project.instance().np
    return int(numCoresStr)


def getParallelType() -> ParallelType:
    ptypeStr = Project.instance().pType
    try:
        return normalize_parallel_type(int(ptypeStr))
    except (TypeError, ValueError):
        return normalize_parallel_type(ptypeStr)


def getHostfile() -> str:
    # Multi-host execution is deferred to V2.
    return ''


def getEnvironment():
    return ParallelEnvironment(getNP(), getParallelType(), getHostfile())


def getDecomposition() -> dict:
    """{'method': scotch|simple|hierarchical, 'n': 'nx ny nz', 'order': 'xyz'}."""
    return Project.instance().decomposition


def setDecomposition(method: str, n: str = '', order: str = 'xyz', extra: dict = None):
    Project.instance().setDecomposition(method, n, order, extra)


def decomposeParDictArguments() -> dict:
    """Keyword arguments for DecomposeParDict from the stored decomposition."""
    decomposition = getDecomposition()
    method = decomposition['method']
    extra = decomposition.get('extra') or {}
    if method not in ('simple', 'hierarchical'):
        # GAP-V01-84, GAP-V01-85: none, random (seed optional); no metis (FF-H1357)
        arguments = {'method': method if method in ('none', 'random', 'multiLevel', 'structured') else 'scotch'}
    else:
        arguments = {'method': method, 'divisions': decomposition['n'], 'order': decomposition['order']}
    if extra.get('seed') and arguments['method'] == 'random':
        arguments['seed'] = extra['seed']
    if arguments['method'] == 'multiLevel':  # GAP-V01-83
        arguments['levels'] = [dict(level) for level in extra.get('levels') or ()]
    if arguments['method'] == 'structured':  # GAP-V01-86
        arguments['structured'] = dict(extra.get('structured') or {})
    if extra.get('constraints'):  # GAP-V01-91..94
        arguments['constraints'] = dict(extra['constraints'])
    return arguments


def setEnvironment(environment: ParallelEnvironment):
    local = ParallelEnvironment(environment.np(), ParallelType.LOCAL_MACHINE, '')
    Project.instance().setParallelEnvironment(local)


# --------------------------------------------------------------------------- #
# Core limit (Project.np is at most max_cores): divisions chosen for the project's own number of
# processes do not multiply to a limited one. The run then uses scotch, which needs none, with the
# constraints kept; the project's decomposition is not changed.
# --------------------------------------------------------------------------- #
_decomposeParDictArgumentsStored = decomposeParDictArguments


def decompositionFits(arguments: dict, np: int) -> bool:
    """Do the arguments of DecomposeParDict give ``np`` domains?"""
    from foamflow_core.openfoam.dictionary.decomposePar_dict import DecomposeParDict
    try:
        DecomposeParDict(None, numCores=np, **arguments)
        return True
    except ValueError:
        return False


def decomposeParDictArguments() -> dict:  # noqa: F811
    """Keyword arguments for DecomposeParDict from the stored decomposition."""
    arguments = _decomposeParDictArgumentsStored()
    from foamflow.coredb.app_settings import AppSettings
    if AppSettings.getMaxCores() is None:
        return arguments
    project, np = Project.instance(), getNP()
    if np < project.storedNp and not decompositionFits(arguments, np):
        import logging
        logging.getLogger(__name__).info(
            'The %s decomposition of the project is for %d processes; scotch is used for the %d the core limit '
            'allows.', arguments['method'], project.storedNp, np)
        limited = {'method': 'scotch'}
        if arguments.get('constraints'):
            limited['constraints'] = arguments['constraints']
        return limited
    return arguments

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


def setEnvironment(environment: ParallelEnvironment):
    local = ParallelEnvironment(environment.np(), ParallelType.LOCAL_MACHINE, '')
    Project.instance().setParallelEnvironment(local)

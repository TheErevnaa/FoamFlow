# -*- coding: utf-8 -*-
"""``catalogue.*``, ``jobs.*`` and ``run.status``."""
from __future__ import annotations

from .. import run_state
from ..catalogue import catalogue, catalogue_hash
from ..operations import Operation, Param


def operations(registry) -> list:
    def _hash() -> str:
        return catalogue_hash(registry)

    def jobs_list() -> list:
        from ..session import current
        return [h.describe() for h in current().jobs.values()]

    def jobs_get(job_id: str) -> dict:
        from ..session import current
        return current().job(job_id).describe()

    def jobs_cancel(job_id: str) -> dict:
        from ..session import current
        handle = current().job(job_id)
        handle.cancel()
        return handle.describe()

    job_p = Param('job_id', 'string', description='the id a long-running command answered with')
    return [
        Operation('catalogue.get', 'catalogue', lambda: catalogue(registry), result='object',
                  needs_case=False, description='every field and operation, sorted'),
        Operation('catalogue.hash', 'catalogue', _hash, result='string', needs_case=False,
                  description='sha256 of the catalogue JSON'),
        Operation('jobs.list', 'jobs', jobs_list, result='array', needs_case=False,
                  description='the long-running commands of this session'),
        Operation('jobs.get', 'jobs', jobs_get, (job_p,), result='object', errors=('not_found',),
                  needs_case=False, description='state, progress, and the result or error when done'),
        Operation('jobs.cancel', 'jobs', jobs_cancel, (job_p,), result='object', errors=('not_found',),
                  needs_case=False, description='ask a running job to stop'),
        Operation('run.status', 'run', run_state.snapshot, result='object', needs_case=False,
                  description='solver, batch and workflow state, read without Qt widgets'),
    ]


__all__ = ['operations']

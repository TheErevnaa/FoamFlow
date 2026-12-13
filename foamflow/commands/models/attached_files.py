# -*- coding: utf-8 -*-
"""Attached data files (work package S1-5): the externalDataFiles registry the
Attached Data Files panel of the Models page edits
(``foamflow/view/setup/models/attached_files_panel.py``).

Each attachment is a (role, source, target) triple stored by
``SpeciesCombustionModelDB.setExternalDataFile``; at case generation the file
is copied verbatim into the case (RawDataFile).

``models.attached_files.list``    the registry, {role: {src, target}}
``models.attached_files.attach``  the Attach button (the panel's three checks
                                  refuse with the panel's own sentences)
``models.attached_files.remove``  the Remove button
"""
from __future__ import annotations

from pathlib import Path

from ..errors import FieldError, ValidationFailed

REQUIRED = 'Role and Source are required.'
LEAVES_CASE = 'The target must be a relative path inside the case folder.'
MISSING = 'Source file does not exist:\n'


def attach_problem(role, src, target):
    """(field, sentence) when the panel refuses the attachment, else None."""
    from foamflow.openfoam.constant.external_attachments import target_leaves_case
    if not role or not src:
        return ('role' if not role else 'source'), REQUIRED
    if target_leaves_case(target or stored_target(role)):     # FF-0480: the target that will be stored
        return 'target', LEAVES_CASE
    if not Path(src).is_file():
        return 'source', MISSING + src
    return None


def list_files() -> dict:
    from ..transaction import require_case
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    db = require_case()
    try:
        files = SpeciesCombustionModelDB.getExternalDataFiles(db)
    except Exception:  # noqa: BLE001 - as the panel: an unreadable registry lists nothing
        files = {}
    return {'files': [{'role': role, 'src': info.get('src', ''), 'target': info.get('target', '')}
                      for role, info in sorted(files.items())]}


def attach(role: str, source: str, target: str = '') -> dict:
    """AttachedFilesPanel._attach: values are stripped as the panel strips them."""
    from foamflow.coredb import coredb
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    role, src, target = (role or '').strip(), (source or '').strip(), (target or '').strip()
    problem = attach_problem(role, src, target)
    if problem:
        field, sentence = problem
        raise ValidationFailed(sentence, errors=[FieldError(field, 'schema_refused', sentence)])
    SpeciesCombustionModelDB.setExternalDataFile(role, src, target, coredb.CoreDB())
    return {'role': role, 'src': src, 'target': target}


def remove(role: str) -> dict:
    """AttachedFilesPanel._removeSelected: drop the role's entry (absent: nothing)."""
    from foamflow.coredb import coredb
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    db = coredb.CoreDB()
    present = role in SpeciesCombustionModelDB.getExternalDataFiles(db)
    SpeciesCombustionModelDB.removeExternalDataFile(role, db)
    return {'role': role, 'removed': present}


def operations() -> list:
    from ..operations import Operation, Param
    src = 'foamflow/view/setup/models/attached_files_panel.py '
    return [
        Operation('models.attached_files.list', 'models', list_files, (), result='object',
                  errors=('no_case',), description='{files: [{role, src, target}]} sorted by role',
                  source=src + 'AttachedFilesPanel.load'),
        Operation('models.attached_files.attach', 'models', attach,
                  (Param('role', 'string', description='the registry key, e.g. saturation_table'),
                   Param('source', 'string', kind='path', description='the data file to copy into the case'),
                   Param('target', 'string', required=False, default='',
                         description="case path: constant/<target> unless prefixed system/ or validation/; "
                                     "'' = the role's default")),
                  result='object', errors=('validation_failed', 'no_case', 'persistence_failed'),
                  description='{role, src, target}: add or replace the role (refused: no role or source, a '
                              'target outside the case, a source that is not a file)',
                  writes=True, transaction='command', paths_declared=True,
                  source=src + 'AttachedFilesPanel._attach'),
        Operation('models.attached_files.remove', 'models', remove,
                  (Param('role', 'string', description='the registry key to drop'),),
                  result='object', errors=('no_case', 'persistence_failed'),
                  description='{role, removed}: the Remove button', writes=True, transaction='command',
                  source=src + 'AttachedFilesPanel._removeSelected'),
    ]


# ==== step 4 S5 tail block (FF-0480) ======================================================================
# Appended so no register-cited line above moves.
def stored_target(role) -> str:
    """The target the store keeps for a blank target: the role's default file name, or the role's
    own text (``SpeciesCombustionModelDB.setExternalDataFile``). ``attach_problem`` checks this one,
    so a blank target with a role like '../escape' is refused at Attach, not at case generation."""
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    return SpeciesCombustionModelDB.KNOWN_DATA_FILE_ROLES.get(role, role)
# ==== end of the step 4 S5 tail block ====================================================================


# ==== FF-0481 tail block ===================================================================================
# Appended so no register-cited line above moves (attached_files.py:63-70 keeps its place).
# * An unreadable registry is refused with the reason, not listed as empty: an empty list would say
#   "nothing attached" while case generation copies nothing it cannot read either.
# * Remove needs an open project (require_case) and stores inside a transaction (with coredb.CoreDB()).
REGISTRY_UNREADABLE = ('The attached data files registry of this case (models/chemistry/externalDataFiles '
                       'in its configuration) could not be read: {error}. Reopen the case; if this message '
                       'stays, repair or remove that element of the configuration, then attach the files again.')


def _registry(db) -> dict:
    """The registry {role: {src, target}}, or PreconditionFailed (reason ``registry_unreadable``)
    with the reason and what to do. SpeciesCombustionModelDB.getExternalDataFiles answers an
    empty registry for a store it cannot walk, so the store is walked here first."""
    from ..errors import PreconditionFailed
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    try:
        root = db.getRoot()
        container = root.find('.//models/chemistry/externalDataFiles', namespaces={'': 'https://foamflow.org'})
        if container is not None:
            for f in container.findall('file', namespaces={'': 'https://foamflow.org'}):
                f.get('role', '')
        return SpeciesCombustionModelDB.getExternalDataFiles(db)
    except Exception as e:  # noqa: BLE001 - every failure to walk the store is the same refusal
        raise PreconditionFailed(REGISTRY_UNREADABLE.format(error=e or type(e).__name__),
                                 reason='registry_unreadable') from e


def _list_files_refusing() -> dict:
    """models.attached_files.list: the registry sorted by role; an unreadable registry is refused."""
    from ..transaction import require_case
    db = require_case()
    files = _registry(db)
    return {'files': [{'role': role, 'src': info.get('src', ''), 'target': info.get('target', '')}
                      for role, info in sorted(files.items())]}


def _remove_in_transaction(role: str) -> dict:
    """AttachedFilesPanel._removeSelected: drop the role's entry (absent: nothing), with an open
    project only, inside one store transaction."""
    from ..transaction import require_case
    from foamflow.coredb import coredb
    from foamflow.coredb.species_combustion_model_db import SpeciesCombustionModelDB
    require_case()
    with coredb.CoreDB() as db:
        present = role in _registry(db)
        SpeciesCombustionModelDB.removeExternalDataFile(role, db)
    return {'role': role, 'removed': present}


def _operations_with_refusals() -> list:
    """The operations, with the registry refusal declared on list and remove."""
    import dataclasses
    ops = []
    for op in _operations_with_refusals.__wrapped__():
        if op.id in ('models.attached_files.list', 'models.attached_files.remove'):
            op = dataclasses.replace(op, errors=tuple(op.errors) + ('precondition_failed',))
        ops.append(op)
    return ops


_list_files_refusing.__wrapped__ = list_files
list_files = _list_files_refusing
_remove_in_transaction.__wrapped__ = remove
remove = _remove_in_transaction
_operations_with_refusals.__wrapped__ = operations
operations = _operations_with_refusals
# ==== end of the FF-0481 tail block ========================================================================

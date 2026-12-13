# -*- coding: utf-8 -*-
"""D-DM3 item 2 (owner's answer to Q-RDM2-2, 2026-11-19): a six-DoF table imported in the
Six-DoF Motion dialog is held with that motion function in the Dynamic Mesh page's draft,
not stored at the dialog's OK. The page's Save sends the held tables to
``dynamic_mesh.model.set`` (``imports``), which checks them and stores them with the model in
the command's transaction: everything or nothing. Leaving the page without Save (or Cancel
on the motion definition / point motion dialog that holds the function copy) stores nothing.

An import is ``{'function': <motion function uuid>, 'file_name': <name in constant/>,
'text': <the table's text>}``; the model's function with that uuid must be a sixDoFMotion
function. The project keeps it under the function's uuid (six_dof_data_file).
"""
from __future__ import annotations

from .rules import DynamicMeshInputError

_ATTR = '_heldSixDoFImport'      # (file name, text) on a MotionFunction of the draft
_PATH = '_heldSixDoFImportPath'  # the file picked, when the dialog picked it in this session
KEYS = ('function', 'file_name', 'text')


def hold(mf, imported, path=None) -> None:
    """Hold ``imported`` ((file name, text)) with ``mf``; deepcopy carries it. ``path`` is the
    file the dialog picked: the motion function's plain dict then names it as ``import_file``
    (motion_rules.motion_function_values), as the dialog's own dict did before its OK."""
    setattr(mf, _ATTR, (str(imported[0]), str(imported[1])))
    if path:
        setattr(mf, _PATH, str(path))
    elif hasattr(mf, _PATH):
        delattr(mf, _PATH)


def held(mf):
    """The (file name, text) held with ``mf``, or None."""
    return getattr(mf, _ATTR, None)


def held_path(mf):
    """The picked file of the table held with ``mf``, or None."""
    return getattr(mf, _PATH, None) if held(mf) is not None else None


def functions(model):
    """Every motion function of ``model`` (the root and each region motion): the motion
    definitions' and the moving boundaries' functions."""
    parts = [model] + list(getattr(model, 'regionMotions', None) or [])
    for part in parts:
        for md in part.motionDefinitions:
            yield from md.motionFunctions
        for entry in part.movingBoundaries:
            yield from entry.motionFunctions


def collect(model) -> list:
    """The ``imports`` of ``dynamic_mesh.model.set`` for every table held in ``model``."""
    return [{'function': str(mf.uuid), 'file_name': imp[0], 'text': imp[1]}
            for mf in functions(model) if (imp := held(mf)) is not None]


def any_held(model) -> bool:
    return any(held(mf) is not None for mf in functions(model))


def drop(model) -> None:
    """Forget every held table (after the Save stored them)."""
    for mf in functions(model):
        for attr in (_ATTR, _PATH):
            if hasattr(mf, attr):
                delattr(mf, attr)


def resolve(imports, model) -> dict:
    """{function uuid: (motion function of ``model``, (file name, text))} for ``imports``;
    DynamicMeshInputError for a malformed list, an unknown function or one that is not a
    sixDoFMotion function."""
    if imports in (None, []):
        return {}
    if not isinstance(imports, list):
        raise DynamicMeshInputError('imports: a list of {function, file_name, text}', field='imports',
                                    reason='not_a_list')
    by_uuid = {str(mf.uuid): mf for mf in functions(model)}
    out = {}
    for i, item in enumerate(imports):
        if not isinstance(item, dict) or set(item) != set(KEYS) or not all(isinstance(item[k], str) for k in KEYS):
            raise DynamicMeshInputError(f'imports[{i}]: an object with the texts {list(KEYS)}', field='imports',
                                        reason='not_an_import')
        uid = item['function']
        if not item['file_name'].strip():
            raise DynamicMeshInputError(f'imports[{i}]: file_name is empty', field='file_name',
                                        reason='empty')
        mf = by_uuid.get(uid)
        if mf is None:
            raise DynamicMeshInputError(f'imports[{i}]: the model has no motion function {uid!r}',
                                        field='function', reason='unknown_function')
        if mf.functionType.value != 'sixDoFMotion':
            raise DynamicMeshInputError(f'imports[{i}]: motion function {uid!r} is {mf.functionType.value!r}, '
                                        f'not sixDoFMotion', field='function', reason='not_six_dof')
        if uid in out:
            raise DynamicMeshInputError(f'imports[{i}]: a second import for motion function {uid!r}',
                                        field='function', reason='duplicate')
        out[uid] = (mf, (item['file_name'], item['text']))
    return out


def check(resolved: dict) -> None:
    """Each function with its table: a data file entry of the function names the table in
    constant/ (the dialog's Import... points the entries at it, and the case writer copies a
    table only under a name an entry references), then the Six-DoF Motion dialog's OK
    (nothing kept)."""
    from foamflow.openfoam.constant.six_dof_data_file import referencedConstantName
    from .model_items import check_function
    for uid, (mf, imported) in resolved.items():
        named = {referencedConstantName(mf.sixDoF.translationFile), referencedConstantName(mf.sixDoF.rotationFile)}
        if imported[0] not in named:
            raise DynamicMeshInputError(f'imports: no data file entry of motion function {uid!r} names '
                                        f'constant/{imported[0]}', field='file_name', reason='not_referenced')
        check_function(mf, imported)


def store(resolved: dict) -> None:
    """Keep each table with the project (inside the command's transaction)."""
    from foamflow.openfoam.constant.six_dof_data_file import storeImportedDataFile
    for mf, (name, text) in resolved.values():
        storeImportedDataFile(mf, name, text)

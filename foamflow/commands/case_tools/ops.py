# -*- coding: utf-8 -*-
"""Operations of the family ``case_tools`` (work package S5-6 part B): the Case
Tools menu on the open case's folder. None writes the store."""
from __future__ import annotations

import asyncio
import logging
from pathlib import Path

from ..errors import NotFound, PreconditionFailed
from ..operations import Operation, Param
from . import rules

FAMILY = 'case_tools'
logger = logging.getLogger(__name__)

_STRS = {'type': 'array', 'items': {'type': 'string'}}
_NODE = {'type': 'object', 'required': ['name', 'path', 'kind', 'children'], 'properties': {
    'name': {'type': 'string'}, 'path': {'type': 'string'},
    'kind': {'type': 'string', 'enum': ['dir', 'file', 'missing']},
    'children': {'type': 'array', 'items': {'type': 'object'}}}}


def _root():
    """The case folder the window's Case Tools act on (no case loaded: refused)."""
    from foamflow.openfoam.file_system import FileSystem
    root = FileSystem.caseRoot()
    if root is None:
        raise PreconditionFailed('No case loaded.', reason='no_case_folder')
    return Path(root)


def _solver_busy() -> bool:
    from .. import run_state
    return run_state.solver_busy()


def time_dirs_plan() -> dict:
    return rules.time_dirs_plan(_root())


async def time_dirs_clean() -> dict:
    root = _root()
    if _solver_busy():
        raise PreconditionFailed('Stop the calculation before cleaning time directories.', reason='solver_running')
    plan = rules.time_dirs_plan(root)
    count = await asyncio.to_thread(rules.clean_time_dirs, root)
    return {'removed': count, 'times': plan['remove'], 'kept': plan['keep']}


def post_processing_plan() -> dict:
    return rules.post_processing_plan(_root())


async def post_processing_clean() -> dict:
    root = _root()
    plan = rules.post_processing_plan(root)
    if not plan['exists']:
        raise PreconditionFailed('No postProcessing directory found.', reason='no_post_processing')
    await asyncio.to_thread(rules.clean_post_processing, root)
    return {'removed': True, 'entries': plan['entries']}


def foam_file_create() -> dict:
    _root()
    foam = rules.create_foam_file()
    return {'path': str(foam), 'name': foam.name}


def folder_open() -> dict:
    root = _root()
    if not root.is_dir():
        raise PreconditionFailed('No case loaded.', reason='no_case_folder')
    return {'path': str(root), 'opened_with': rules.open_folder(root)}


def validate() -> dict:
    issues = rules.validate_case(_root(), logger)
    return {'valid': not issues, 'issues': issues}


def files_list() -> dict:
    root = _root()
    if not root.exists():
        return {'root': str(root), 'tree': []}
    return {'root': str(root), 'tree': rules.preview_tree(root)}


def files_read(entry: str) -> dict:
    path = entry
    root = _root()
    try:
        target = rules.resolve_in_case(root, path)
    except rules.CaseToolsInputError as ex:
        raise PreconditionFailed(str(ex), reason=ex.reason) from None
    if not target.exists():
        raise NotFound(f'{path} does not exist in the case folder', reason='no_such_file')
    return {'path': path, 'kind': 'file' if target.is_file() else 'dir', 'text': rules.preview_text(target)}


def operations() -> list:
    busy = dict(errors=('precondition_failed', 'validation_failed'), needs_case=False)
    busy_destructive = dict(busy, errors=busy['errors'] + ('confirm_required',))
    return [
        Operation('case_tools.time_dirs.plan', FAMILY, time_dirs_plan, (), result='object', **busy,
                  result_schema={'type': 'object', 'required': ['times', 'keep', 'remove'], 'properties': {
                      'times': _STRS, 'keep': _STRS, 'remove': _STRS}},
                  description='the time folders Clean Intermediate Time Directories would remove (all but the '
                  'start and the latest; processorN folders too)'),
        Operation('case_tools.time_dirs.clean', FAMILY, time_dirs_clean, (), result='object', reads=True,
                  destructive=True, plan_op='case_tools.time_dirs.plan', long_running=True, **busy_destructive,
                  result_schema={'type': 'object', 'required': ['removed', 'times', 'kept'], 'properties': {
                      'removed': {'type': 'integer'}, 'times': _STRS, 'kept': _STRS}},
                  writes=True, description='Case Tools > Clean Intermediate Time Directories (refused while a solver or a '
                  'batch runs); the results caches are dropped',
                  source='view.main_window.main_window.MainWindow._cleanTimeDirs'),
        Operation('case_tools.post_processing.plan', FAMILY, post_processing_plan, (), result='object', **busy,
                  result_schema={'type': 'object', 'required': ['exists', 'path', 'entries'], 'properties': {
                      'exists': {'type': 'boolean'}, 'path': {'type': 'string'}, 'entries': _STRS}},
                  description='whether a postProcessing folder exists and what it holds'),
        Operation('case_tools.post_processing.clean', FAMILY, post_processing_clean, (), result='object',
                  destructive=True, plan_op='case_tools.post_processing.plan', long_running=True, **busy_destructive,
                  result_schema={'type': 'object', 'required': ['removed', 'entries'], 'properties': {
                      'removed': {'type': 'boolean'}, 'entries': _STRS}},
                  writes=True, description='Case Tools > Clean Post-Processing Data: remove the whole postProcessing folder',
                  source='view.main_window.main_window.MainWindow._cleanPostProcessing'),
        Operation('case_tools.foam_file.create', FAMILY, foam_file_create, (), result='object', **busy,
                  result_schema={'type': 'object', 'required': ['path', 'name'], 'properties': {
                      'path': {'type': 'string'}, 'name': {'type': 'string'}}},
                  writes=True, description='Case Tools > Create OpenFOAM Marker File (the .foam file post-processors open)',
                  source='view.main_window.main_window.MainWindow._createFoamFile'),
        Operation('case_tools.folder.open', FAMILY, folder_open, (), result='object', **busy,
                  result_schema={'type': 'object', 'required': ['path', 'opened_with'], 'properties': {
                      'path': {'type': 'string'}, 'opened_with': {'type': 'string'}}},
                  description="Case Tools > Open Case Folder: show the case folder in the system's file browser",
                  source='view.main_window.main_window.MainWindow._openCaseFolder'),
        Operation('case_tools.validate', FAMILY, validate, (), result='object', **busy,
                  result_schema={'type': 'object', 'required': ['valid', 'issues'], 'properties': {
                      'valid': {'type': 'boolean'}, 'issues': _STRS}},
                  description='Case Tools > Validate Case Before Run: system/ and constant/, controlDict, '
                  'fvSchemes and fvSolution, legacy solver keywords in system/',
                  source='view.main_window.main_window.MainWindow._validateCase'),
        Operation('case_tools.files.list', FAMILY, files_list, (), result='object', **busy,
                  result_schema={'type': 'object', 'required': ['root', 'tree'], 'properties': {
                      'root': {'type': 'string'}, 'tree': {'type': 'array', 'items': _NODE}}},
                  description='Case Tools > Preview Generated Files: the tree of 0/, constant/ and system/',
                  source='view.main_window.menu.dict_preview_dialog.DictPreviewDialog._buildTree'),
        Operation('case_tools.files.read', FAMILY, files_read,
                  (Param('entry', 'string', description="a node's path of case_tools.files.list, relative to the case "
                         '(not a file-system path: the operation confines it to the case, outside_case)'),),
                  result='object', errors=('precondition_failed', 'not_found', 'validation_failed'), needs_case=False,
                  paths_declared=True,
                  result_schema={'type': 'object', 'required': ['path', 'kind', 'text'], 'properties': {
                      'path': {'type': 'string'}, 'kind': {'type': 'string', 'enum': ['file', 'dir']},
                      'text': {'type': 'string'}}},
                  description='what the preview shows for an entry: the file text, or the folder line',
                  source='view.main_window.menu.dict_preview_dialog.DictPreviewDialog._onFileSelected'),
    ]

# -*- coding: utf-8 -*-
"""Operations of the family ``help`` (work package S5-6 part B): read-only."""
from __future__ import annotations

from ..operations import Operation
from . import rules

FAMILY = 'help'

_STR = {'type': 'string'}


def licenses() -> dict:
    return {'software': [{'name': n, 'version': v, 'url': u, 'licence': lic, 'licence_url': lu}
                         for n, v, u, lic, lu in rules.SOFTWARES]}


def material_library_attribution() -> dict:
    files = []
    for title, path, markdown in rules.attribution_files():
        files.append({'title': title, 'name': path.name, 'markdown': bool(markdown),
                      'text': path.read_text(encoding='utf-8', errors='replace')})
    return {'folder': str(rules.library_dir()), 'files': files}


def capability_matrix() -> dict:
    rows = []
    for family in rules.capability_families():
        cells = rules.capability_row(family)
        rows.append(dict(zip(('physics', 'status', 'gui_support', 'dict_writer', 'validation', 'test_case'),
                             cells), **rules.capability_detail(family)))
    return {'columns': list(rules.COLUMNS), 'rows': rows}


def operations() -> list:
    return [
        Operation('help.licenses', FAMILY, licenses, (), result='object', needs_case=False,
                  errors=('internal_error',),
                  result_schema={'type': 'object', 'required': ['software'], 'properties': {'software': {
                      'type': 'array', 'items': {'type': 'object', 'properties': {
                          'name': _STR, 'version': _STR, 'url': _STR, 'licence': _STR, 'licence_url': _STR}}}}},
                  description='Help > About > Third-party Softwares: name, version and licence of each',
                  source='view.main_window.menu.help.license_dialog.LicenseDialog'),
        Operation('help.material_library_attribution', FAMILY, material_library_attribution, (),
                  result='object', needs_case=False, errors=('execution_failed',),
                  result_schema={'type': 'object', 'required': ['folder', 'files'], 'properties': {
                      'folder': _STR, 'files': {'type': 'array', 'items': {'type': 'object', 'properties': {
                          'title': _STR, 'name': _STR, 'markdown': {'type': 'boolean'}, 'text': _STR}}}}},
                  description='Help > About > Material Library Data: the attribution and licence files (one '
                  'tab each in the dialog), with their text; a file that cannot be read is execution_failed '
                  '(reason os_error, details.path)',
                  source='view.main_window.menu.help.material_library_attribution_dialog'),
        Operation('help.capability_matrix', FAMILY, capability_matrix, (), result='object', needs_case=False,
                  errors=('execution_failed',),
                  result_schema={'type': 'object', 'required': ['columns', 'rows'], 'properties': {
                      'columns': {'type': 'array', 'items': _STR},
                      'rows': {'type': 'array', 'items': {'type': 'object', 'properties': {
                          'physics': _STR, 'status': _STR, 'gui_support': _STR, 'dict_writer': _STR,
                          'validation': _STR, 'test_case': _STR, 'key': _STR, 'status_detail': _STR,
                          'executable': {'type': ['string', 'null']}, 'solver_module': _STR,
                          'support_reason': _STR, 'known_gaps': {'type': 'array', 'items': _STR},
                          'blocking_work': _STR}}}}},
                  description='Help > OpenFOAM v13 Capability Matrix: each physics family, its status and '
                  'support, and the details the dialog shows for a selected row',
                  source='view.main_window.menu.help.capability_matrix_dialog.CapabilityMatrixDialog'),
    ]

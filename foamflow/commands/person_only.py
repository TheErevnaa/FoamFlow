# -*- coding: utf-8 -*-
"""Operations kept for people only (Q-KRW-3, owner's decision 2026-11-20).

The main window routes its own writes through operations (FF-0462, one code
path), so these exist in the registry and the window calls them in-process.
They store the window's own preferences (its rectangle, maximised state and
Classic splitter sizes; where File > Load Mesh starts), which have no meaning
for an API client and no OpenFOAM v13 meaning. As FF-0290 keeps the Local API
switch and "Disconnect clients" for people only, they are not offered to API
clients: the Local API leaves them out of the catalogue it serves and refuses
a call to them with the reason below (foamflow/local_api/bridge.py, tail).

Same group as FF-0290: ``person_only`` (planning/app_api/CLIENT_ONLY_REVIEWED.csv,
REVIEWED_GROUPS of tools/app_api/generate_control_coverage.py). That list names
CONTROLS of the inventory, and every id it names must be in the inventory. These
four are operations with no control of their own (the window stores its layout
at close; the Load Mesh pickers load a mesh, which the API does through
mesh.import.run), so they are not rows there. FF-0290's controls have no
operation, so nothing reaches them; these do have operations, so the runner
refuses them, using the same group name as the refusal reason.
"""
from __future__ import annotations

import copy
from typing import Optional

#: the code and details reason of the refusal an API client gets
CODE = 'precondition_failed'
REASON = 'person_only'

_LAYOUT = ('{op} is for people only: it stores the main window\'s own size, maximised state and Classic '
           'splitter sizes, which an API client does not have. Not offered through the API: resize or move '
           'the window itself; the window stores its layout when it closes')
_MESH_DIR = ('{op} is for people only: it is where the window\'s File > Load Mesh file dialog starts, a '
             'preference of the person at the window. Not offered through the API: an API client names the '
             'mesh path in mesh.import.run instead')

PERSON_ONLY = {
    'app_settings.main_window_layout.get': _LAYOUT,
    'app_settings.main_window_layout.set': _LAYOUT,
    'app_settings.recent_mesh_directory.get': _MESH_DIR,
    'app_settings.recent_mesh_directory.set': _MESH_DIR,
}


def reason(op_id: str) -> Optional[str]:
    """The refusal message when ``op_id`` is for people only, else None."""
    text = PERSON_ONLY.get(op_id)
    return None if text is None else text.format(op=op_id)


def offered(catalogue: dict) -> dict:
    """``catalogue`` (catalogue.get's result) without the people-only
    operations; its ``counts.operations`` follows."""
    if not isinstance(catalogue, dict) or not isinstance(catalogue.get('operations'), list):
        return catalogue
    out = copy.copy(catalogue)
    gone = [op for op in catalogue['operations'] if isinstance(op, dict) and op.get('id') in PERSON_ONLY]
    out['operations'] = [op for op in catalogue['operations'] if not any(op is g for g in gone)]
    counts = catalogue.get('counts')
    if gone and isinstance(counts, dict):
        counts = dict(counts)
        for op in gone:      # as Registry.schema_counts counts them
            key = 'schema_attached' if op.get('schema_attached') else \
                'schema_open' if op.get('schema') == 'open' else 'schema_derived'
            for k in ('operations', key):
                if isinstance(counts.get(k), int):
                    counts[k] -= 1
        out['counts'] = counts
    return out


__all__ = ['PERSON_ONLY', 'CODE', 'REASON', 'reason', 'offered']

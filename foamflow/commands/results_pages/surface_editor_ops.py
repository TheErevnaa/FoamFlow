# -*- coding: utf-8 -*-
"""S6Bc: the surface editor's eye and Export... as operations (every kind).

* ``results.surfaces.editor.state`` -- query: the surface the editor shows
  (kind, name, saved), its eye (enabled, shown) and its export settings and
  status line.
* ``results.surfaces.editor.eye.set`` -- the eye: show or hide the saved
  surface in the 3D view (the Results workspace's visibility model; view
  state, nothing is written to the store).
* ``results.surfaces.editor.export`` -- Export...: write the surface the form
  describes, with its fields, from the results the window holds (the current
  time, or every time when "Every time" is ticked), in the editor's export
  format, to ``path``.

The provider is the editor's ``SurfaceEditorCommandHost``
(foamflow/view/results/workspace/surface_editor.py, attached as
``surface_editor`` by every editor built; the last one is asked). No editor:
``precondition_failed`` reason ``no_window``.
"""
from __future__ import annotations

import dataclasses

from ..operations import Param
from ..shell import kit
from .surfaces import FAMILY          # 'results.surfaces': 'results' is the adapters' contract family

PART = 'surface_editor'
_SE = 'view.results.workspace.surface_editor.SurfaceEditor'


def _path(path=None, **rest):
    return dict(rest, path=str(kit.output_path(path)))


def operations() -> list:
    return [dataclasses.replace(op, family=FAMILY) for op in _live()]


def _live() -> list:
    return [
        kit.live('results.surfaces.editor.state', PART, 'editorState',
                 result='{kind: string|null, name: string, saved: boolean, '
                        'eye: {enabled: boolean, shown: boolean|null}, '
                        'export: {format: string, all_times: boolean, status: string}}',
                 description='query: the surface the editor shows (kind, name, saved), its eye (enabled: a saved '
                             'surface in the Results workspace; shown) and its export format, Every time and '
                             'status line', source=f'{_SE}._refreshChrome'),
        kit.live('results.surfaces.editor.eye.set', PART, 'eyeSet',
                 (Param('shown', 'boolean', description='shown in the 3D view or hidden'),),
                 result='{shown: boolean}',
                 description='The eye: show or hide the saved surface in the 3D view (view state, nothing '
                             'stored). A surface not saved yet: precondition_failed reason not_saved; the editor '
                             'outside the Results workspace: reason no_workspace. Result {shown}',
                 source=f'{_SE}._eyeToggled'),
        kit.live('results.surfaces.editor.export', PART, 'export',
                 (Param('path', 'string', kind='path_out',
                        description='the file to write (with Every time ticked: the name the time series is '
                                    'numbered from)'),),
                 check=_path, long_running=True, errors=('execution_failed',),
                 result='{written: [string], status: string}',
                 description='Export...: the surface the form describes, with its fields, from the results the '
                             'window holds (the current time, or every time with Every time ticked) in the '
                             'editor\'s export format. Nothing written (no results loaded, a form error, STL for '
                             'lines, ...): execution_failed with the status line. Result {written, status}',
                 source=f'{_SE}.exportAsync'),
    ]


__all__ = ['operations', 'PART']

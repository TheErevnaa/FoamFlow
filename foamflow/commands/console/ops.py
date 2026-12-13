# -*- coding: utf-8 -*-
"""The console operations (see the package docstring)."""
from __future__ import annotations

from ..operations import TEXT_LINES
from ..shell import kit
from ..shell.kit import Param, live

FILTERS = ('all', 'problems')
STREAMS = ('stdout', 'stderr')


def _console_log():
    from ..monitoring.log import console_log_operation
    return console_log_operation(STREAMS)


def _flag(name, desc):
    return Param(name, 'boolean', description=desc)


def operations() -> list:
    c = 'console'
    tp = kit.text_params
    return [
        live('console.state', c, 'state',
             description='The Console now: filter, fold, follow, wrap, the Find text and its matches, the '
                         'lines held and shown, the warning count, whether an earlier part of the log is '
                         'held back (Load full log), the cursor line and selection.'),
        live('console.text', c, 'shownLines', tp(), result=TEXT_LINES, text_source=True, check=kit.check_page,
             description='The lines the Console shows now (after its filter and fold), paged.'),
        live('console.lines', c, 'heldLines', tp(), result=TEXT_LINES, text_source=True, check=kit.check_page,
             description='Every line the Console holds (before its filter and fold; at most 100 000), paged.'),
        _console_log(),           # read from the file, no window (foamflow/commands/monitoring/log.py)
        live('console.filter.set', c, 'setFilter', [Param('mode', 'string', choices=FILTERS,
                                                          description='all lines, or warnings and errors')],
             description='The filter box: All lines / Warnings and errors.'),
        live('console.search.set', c, 'setSearch', [Param('text', 'string', description='empty: no Find')],
             description='The Find box: highlights every match (case-insensitive).'),
        live('console.find', c, 'find', [Param('backward', 'boolean', required=False, default=False,
                                               description='previous match instead of next')],
             description='Next / previous match of the Find text (wraps round); found says whether one was '
                         'found. Reason no_search_text when the Find box is empty.'),
        live('console.fold.set', c, 'setFold', [_flag('on', 'fold every time step but the newest to one line')],
             description='The Fold toggle.'),
        live('console.follow.set', c, 'setFollow', [_flag('on', 'keep scrolling to the newest line')],
             description='The Follow toggle.'),
        live('console.wrap.set', c, 'setWrap', [_flag('on', 'wrap long lines')],
             description='The Wrap toggle (the Line-Wrap setting).'),
        live('console.jump_to_problem', c, 'jumpToProblem',
             description='The warning count button: scroll to the last warning or error and stop following. '
                         'Reason no_problem when there is none.'),
        live('console.load_full_log', c, 'loadFullLog',
             description='Load full log: read the whole log again (it runs on in the window; '
                         'console.state.truncated turns false when done). Reason not_truncated when the '
                         'whole log is already shown.'),
    ]

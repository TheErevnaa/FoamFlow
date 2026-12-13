# -*- coding: utf-8 -*-
"""A dialog's save refused the input (A2-02).

Raised inside ``with coredb.CoreDB() as db:`` so the transaction rolls back:
a plain ``return`` there leaves the block normally and commits every write
made before the refusal. The message, when given, is shown after the
rollback; an empty one means the widget has already told the user.
"""


class InputRefused(Exception):
    pass

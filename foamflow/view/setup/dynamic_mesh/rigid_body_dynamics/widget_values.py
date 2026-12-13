# -*- coding: utf-8 -*-
"""Plain values of the widgets the rigid-body dialogs use (texts as typed), the
input of the rules in foamflow/commands/dynamic_mesh/rbd_rules.py."""

from foamflow.base.constants import Function1Type


def vector_texts(widget) -> list:
    """A VectorWidget as its three texts."""
    return [widget._x.text(), widget._y.text(), widget._z.text()]


def function1_values(widget, vector_valued: bool = False) -> dict:
    """A Function1 widget (constant / table) as ``{'type', 'constant', 'table'}``; the table is
    what its Show/Edit sheet holds."""
    table = widget._inputs[Function1Type.TABLE].data() if Function1Type.TABLE in widget._inputs else None
    if vector_valued:
        return {'type': widget._type.currentData().value, 'constant': vector_texts(widget._constant),
                'table': [[r.t, r.x, r.y, r.z] for r in table or []]}
    return {'type': widget._type.currentData().value, 'constant': widget._constant.text(),
            'table': [[r.t, r.v] for r in table or []]}

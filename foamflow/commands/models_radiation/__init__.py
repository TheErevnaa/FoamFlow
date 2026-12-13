# -*- coding: utf-8 -*-
"""Radiation and solar load commands (stream S1, work package S1-3).

``models.radiation.get`` / ``models.radiation.save`` / ``models.radiation.preview``;
see ``radiation.py``. Control coverage: ``coverage.py``.
"""
from __future__ import annotations


def register(registry) -> None:
    from . import radiation
    registry.add_operations(radiation.operations())


# local API review G-S1: the family runs _conform like the other families (field codes in the
# errors.FIELD_CODES vocabulary, the original kept in ``rule``).
_register_unconformed = register


def register(registry) -> None:  # noqa: F811
    from ..models import _Conforming
    return _register_unconformed(_Conforming(registry))


register.__wrapped__ = _register_unconformed

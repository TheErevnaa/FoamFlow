# -*- coding: utf-8 -*-
"""The operations of sub-stream S1c (Euler pair interfacial models,
solidification / melting), joined into the family by ``__init__.register``."""
from __future__ import annotations


def operations() -> list:
    from . import euler_pair
    return euler_pair.operations()

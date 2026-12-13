# -*- coding: utf-8 -*-
"""Operations of stream S1 added after the family was shared with a sibling
stream (S1-6 part B onward); joined into ``__init__.register`` by one line."""
from __future__ import annotations


def register(registry) -> None:
    from . import multiphase, solidification, species_combustion, summary
    registry.add_operations(solidification.operations())   # S1-6 part B
    registry.add_operations(summary.operations())          # S1-6 part B
    registry.add_operations(species_combustion.operations())  # S1-2
    registry.add_operations(multiphase.operations())          # S1-1

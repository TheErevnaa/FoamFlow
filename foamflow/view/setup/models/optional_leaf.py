# -*- coding: utf-8 -*-
"""Read / write one optional string leaf (R2-fix5 GFVM, MA-069/070/071).

The leaf is absent from a project that never set it, so a blank value on an
absent leaf writes nothing (the XML of an untouched project is unchanged).
The functions live in the command layer (foamflow/commands/models/leaves.py,
work package S1-5); this module keeps the names the views import.
"""
from foamflow.commands.models.leaves import read_optional_leaf, write_optional_leaf  # noqa: F401

__all__ = ['read_optional_leaf', 'write_optional_leaf']

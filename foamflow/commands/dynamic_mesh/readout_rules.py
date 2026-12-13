# -*- coding: utf-8 -*-
"""Read-only panels of the Dynamic Mesh page (work package S5-2): the
dynamicMeshDict preview, as DictPreviewPanel shows it."""
from __future__ import annotations

EMPTY = '# (empty — no dynamic mesh configured)'


def dict_preview(rname: str) -> tuple:
    """(generated, text): the dynamicMeshDict the case write produces for ``rname``, or the
    panel's failure text (``generated`` False)."""
    try:
        from foamflow.openfoam.constant.dynamic_mesh_dict import DynamicMeshDict
        return True, DynamicMeshDict(rname).generatePreview() or EMPTY
    except Exception as exc:  # noqa: BLE001 - the panel shows the reason instead of a preview
        return False, f'# Preview generation failed:\n# {exc}'

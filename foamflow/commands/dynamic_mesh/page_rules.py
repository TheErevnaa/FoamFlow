# -*- coding: utf-8 -*-
"""Rules of the dynamic-mesh page's own controls (work package S5-1 part 4):
the Raw Advanced Dictionary of the Expert / Raw Overrides group and the Region
Motion selector.

The page (view/setup/dynamic_mesh/dynamic_mesh_page.py) applies them to its
draft; the operations of ``ops_page.py`` apply them to the shared model and
store it. Plain functions of plain values; no view import.
"""
from __future__ import annotations

from .rules import DynamicMeshInputError, tr

RAW_KEYS = ('raw_advanced_dict',)
_PAGE = 'DynamicMeshPage'


def raw_advanced_values(options) -> dict:
    """What the Raw Advanced Dictionary box shows (the stored text)."""
    return {'raw_advanced_dict': options.rawAdvancedDict or ''}


def raw_advanced_problem(values: dict) -> tuple:
    """(stripped text, None) or (None, the page's sentence) for ``values``."""
    from foamflow.openfoam.raw_dict_text import raw_dict_problem
    unknown = sorted(set(values) - set(RAW_KEYS))
    if unknown:
        return None, f'unknown key(s): {", ".join(unknown)}'
    text = values.get('raw_advanced_dict', '')
    if not isinstance(text, str):
        return None, 'Raw Advanced Dictionary: the text must be a string.'
    text = text.strip()
    problem = raw_dict_problem(text)  # FA-A64-1: refused at entry
    if problem:
        return None, f'Raw Advanced Dictionary: {problem}.'
    return text, None


def apply_raw_advanced(options, values: dict) -> None:
    """The page's save of the raw box: the text is stored stripped; text that is not a
    keyword: value mapping is refused with the page's sentence (nothing written)."""
    if 'raw_advanced_dict' not in values:
        values = {**values, 'raw_advanced_dict': options.rawAdvancedDict or ''}
    text, problem = raw_advanced_problem(values)
    if problem:
        reason = 'unknown_key' if problem.startswith('unknown key') else 'refused'
        raise DynamicMeshInputError(problem, field='raw_advanced_dict', reason=reason)
    options.rawAdvancedDict = text


def region_choices(regions) -> list:
    """What the Region Motion selector offers: one entry per mesh region, in the store's
    order; none on a single-region case (the selector is hidden there)."""
    regions = list(regions)
    if len(regions) <= 1:
        return []
    return [{'region': r, 'label': r or tr(_PAGE, 'Default Region')} for r in regions]


__all__ = ['RAW_KEYS', 'raw_advanced_values', 'raw_advanced_problem', 'apply_raw_advanced', 'region_choices']


# DMPHYS phase 5, FF-0387 (2026-11-20), at the tail (FF-H712: lines 32-33 are cited): the text is
# dedented before the strip, so a uniformly indented keyword: value mapping is checked (and stored)
# as the mapping it is; strip() alone removed only the first line's indent and the check refused it.
_raw_advanced_problem_stripped = raw_advanced_problem


def raw_advanced_problem(values: dict) -> tuple:     # noqa: F811
    """(dedented and stripped text, None) or (None, the page's sentence) for ``values``."""
    import textwrap
    text = values.get('raw_advanced_dict', '') if isinstance(values, dict) else ''
    if isinstance(text, str):
        values = {**values, 'raw_advanced_dict': textwrap.dedent(text)}
    return _raw_advanced_problem_stripped(values)


raw_advanced_problem.__wrapped__ = _raw_advanced_problem_stripped

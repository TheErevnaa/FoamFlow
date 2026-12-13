# -*- coding: utf-8 -*-
"""FA-A64-1: the raw dictionary boxes (Dynamic Mesh "Raw Advanced Dictionary",
Film raw overrides) are refused at entry when their text does not parse.

The writers merge the text as a YAML mapping of keyword -> value; text that
is not one used to be dropped with a log line while Generate reported success.
"""


def raw_dict_problem(text):
    """None when ``text`` is empty or a YAML mapping, else a sentence for the user."""
    if not (text or '').strip():
        return None
    import yaml
    try:
        data = yaml.safe_load(text)
    except yaml.YAMLError as e:
        mark = getattr(e, 'problem_mark', None)
        where = f' (line {mark.line + 1}, column {mark.column + 1})' if mark is not None else ''
        return f'the text does not parse{where}: {getattr(e, "problem", None) or e}'
    if data is None:
        return None
    if not isinstance(data, dict):
        return 'the text must be keyword: value lines (a mapping), not a single value or a list'
    return None

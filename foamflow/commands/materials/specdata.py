# -*- coding: utf-8 -*-
"""The plain-data (JSON) form of a user library spec (S3-1 part a).

"Save to My Library" of the Material dialog saves a
``foamflow.base.material.library.UserMaterialSpec`` that may carry the
session's fits (model dicts) and the user's measured data points
(``DataPoints`` with numpy arrays), and, from the case, tables (``Table1D``,
``Table2D``), numpy arrays and bib entries. This module gives that spec a
JSON form so it can pass through a command, and reads it back unchanged:

    {"format": "foamflow.user_material_spec/1",
     "name": str, "category": str, "phases": [..], "constants": {..},
     "models": {key: {keyword: value}}, "data_points": [DATA_POINTS..],
     "references": {..}, "bib": {key: BIB} | str, "note": str|null,
     "aliases": [..], "formula": str|null, "cas": str|null,
     "subcategory": str|null, "grade": str|null, "cautions": [..],
     "origin": {..}|null, "phase_change": {..}|null}

    DATA_POINTS = {"name", "property", "T": [..], "values": [..],
                   "p": number | [..] | null, "unit", "source", "note"}

A value that JSON has no word for is a one-key object:

    {"$table1d": {"x": [..], "y": [..]}}
    {"$table2d": {"low": [p, T], "high": [p, T], "values": [[..], ..]}}
    {"$array": nested list}              a numpy array (dtype float or int)
    {"$tuple": [..]}                     a tuple
    {"$float": "nan" | "inf" | "-inf"}   a non-finite number
    {"$bib": {"type": str, "fields": {..}}}  a BibEntry (its key is the map key)
    {"$dict": {..}}                      a dict whose own keys start with "$"

``spec_to_data(spec)`` and ``spec_from_data(data)`` are inverse:
``spec_from_data(spec_to_data(s)) == s`` field by field (arrays compared by
value), and the library writes the same files for both.
"""
from __future__ import annotations

import math

FORMAT = 'foamflow.user_material_spec/1'
FIELDS = ('name', 'category', 'phases', 'constants', 'models', 'data_points', 'references', 'bib', 'note',
          'aliases', 'formula', 'cas', 'subcategory', 'grade', 'cautions', 'origin', 'phase_change')
DATA_POINT_FIELDS = ('name', 'property', 'T', 'values', 'p', 'unit', 'source', 'note')


class SpecDataError(ValueError):
    """The data is not a spec in this form (the message names where)."""


def _encode(value, path):
    import numpy as np
    from foamflow.base.material.library.bibtex import BibEntry
    from foamflow.base.material.library.entry import DataPoints, Table1D, Table2D
    if value is None or isinstance(value, (bool, str)):
        return value
    if isinstance(value, (np.bool_,)):
        return bool(value)
    if isinstance(value, (int, np.integer)):
        return int(value)
    if isinstance(value, (float, np.floating)):
        v = float(value)
        if math.isfinite(v):
            return v
        return {'$float': 'nan' if math.isnan(v) else ('inf' if v > 0 else '-inf')}
    if isinstance(value, Table1D):
        return {'$table1d': {'x': _encode(value.x.tolist(), path), 'y': _encode(value.y.tolist(), path)}}
    if isinstance(value, Table2D):
        return {'$table2d': {'low': list(value.low), 'high': list(value.high),
                             'values': _encode(value.values.tolist(), path)}}
    if isinstance(value, np.ndarray):
        return {'$array': _encode(value.tolist(), path)}
    if isinstance(value, DataPoints):
        raise SpecDataError(f'{path}: data points belong in data_points')
    if isinstance(value, BibEntry):
        return {'$bib': {'type': value.entry_type, 'fields': _encode(dict(value.fields), path)}}
    if isinstance(value, tuple):
        return {'$tuple': [_encode(v, f'{path}[{i}]') for i, v in enumerate(value)]}
    if isinstance(value, list):
        return [_encode(v, f'{path}[{i}]') for i, v in enumerate(value)]
    if isinstance(value, dict):
        if not all(isinstance(k, str) for k in value):
            raise SpecDataError(f'{path}: keys must be strings')
        out = {k: _encode(v, f'{path}.{k}') for k, v in value.items()}
        return {'$dict': out} if any(k.startswith('$') for k in value) else out
    raise SpecDataError(f'{path}: {type(value).__name__} has no plain-data form')


def _decode(value, path, key=None):
    import numpy as np
    from foamflow.base.material.library.bibtex import BibEntry
    from foamflow.base.material.library.entry import Table1D, Table2D
    if isinstance(value, list):
        return [_decode(v, f'{path}[{i}]') for i, v in enumerate(value)]
    if not isinstance(value, dict):
        if value is None or isinstance(value, (bool, int, float, str)):
            return value
        raise SpecDataError(f'{path}: {type(value).__name__} is not plain data')
    if len(value) == 1:
        (tag, body), = value.items()
        try:
            if tag == '$table1d':
                return Table1D(_decode(body['x'], path), _decode(body['y'], path))
            if tag == '$table2d':
                return Table2D(tuple(body['low']), tuple(body['high']), np.asarray(_decode(body['values'], path)))
            if tag == '$array':
                return np.asarray(_decode(body, path))
            if tag == '$tuple':
                return tuple(_decode(body, path))
            if tag == '$float':
                return float(body)
            if tag == '$bib':
                return BibEntry(key=key, entry_type=body['type'], fields=dict(_decode(body['fields'], path)))
            if tag == '$dict':
                return {k: _decode(v, f'{path}.{k}', k) for k, v in body.items()}
        except (KeyError, TypeError, ValueError) as exc:
            raise SpecDataError(f'{path}: bad {tag} ({exc})') from None
        if tag.startswith('$'):
            raise SpecDataError(f'{path}: unknown tag {tag}')
    return {k: _decode(v, f'{path}.{k}', k) for k, v in value.items()}


def _data_point_to(dp, path) -> dict:
    if isinstance(dp, dict):
        from foamflow.base.material.library.entry import DataPoints
        dp = DataPoints(**dp)
    return {f: _encode(getattr(dp, f), f'{path}.{f}') for f in DATA_POINT_FIELDS}


def _data_point_from(data, path):
    from foamflow.base.material.library.entry import DataPoints
    if not isinstance(data, dict):
        raise SpecDataError(f'{path}: an object {list(DATA_POINT_FIELDS)}')
    unknown = sorted(set(data) - set(DATA_POINT_FIELDS))
    if unknown:
        raise SpecDataError(f'{path}: unknown key(s) {unknown}')
    for f in ('name', 'property', 'T', 'values'):
        if f not in data:
            raise SpecDataError(f'{path}: {f} is missing')
    values = {f: _decode(data.get(f), f'{path}.{f}') for f in DATA_POINT_FIELDS}
    import numpy as np
    for f in ('T', 'values'):
        if isinstance(values[f], list):
            values[f] = np.asarray(values[f])
    if isinstance(values['p'], list):
        values['p'] = np.asarray(values['p'])
    return DataPoints(**values)


def spec_to_data(spec) -> dict:
    """The JSON form of a UserMaterialSpec."""
    out = {'format': FORMAT}
    for f in FIELDS:
        value = getattr(spec, f)
        if f == 'data_points':
            out[f] = [_data_point_to(dp, f'data_points[{i}]') for i, dp in enumerate(value or [])]
        elif f == 'bib' and isinstance(value, dict):
            out[f] = {k: _encode(v, f'bib.{k}') for k, v in value.items()}
        else:
            out[f] = _encode(value, f)
    return out


def spec_from_data(data):
    """The UserMaterialSpec of a JSON form (``spec_to_data``); raises SpecDataError."""
    from foamflow.base.material.library import UserMaterialSpec
    if not isinstance(data, dict):
        raise SpecDataError('spec: an object')
    if data.get('format', FORMAT) != FORMAT:
        raise SpecDataError(f'spec.format: {FORMAT!r} expected')
    unknown = sorted(set(data) - set(FIELDS) - {'format'})
    if unknown:
        raise SpecDataError(f'spec: unknown key(s) {unknown}')
    if not isinstance(data.get('name'), str):
        raise SpecDataError('spec.name: a string')
    kw = {}
    for f in FIELDS:
        if f not in data:
            continue
        if f == 'data_points':
            if not isinstance(data[f], list):
                raise SpecDataError('spec.data_points: an array')
            kw[f] = [_data_point_from(dp, f'spec.data_points[{i}]') for i, dp in enumerate(data[f])]
        elif f == 'bib' and isinstance(data[f], dict):
            kw[f] = {k: _decode(v, f'spec.bib.{k}', k) for k, v in data[f].items()}
        else:
            kw[f] = _decode(data[f], f'spec.{f}')
    for f in ('constants', 'models', 'references'):
        if f in kw and not isinstance(kw[f], dict):
            raise SpecDataError(f'spec.{f}: an object')
    if not all(isinstance(m, dict) for m in kw.get('models', {}).values()):
        raise SpecDataError('spec.models: every model is an object of keywords')
    return UserMaterialSpec(**kw)


def data_point_to_data(dp) -> dict:
    """The JSON form of one ``DataPoints`` (or of its dict)."""
    return _data_point_to(dp, 'data_point')


def data_point_from_data(data):
    """The ``DataPoints`` of a JSON form; raises SpecDataError."""
    return _data_point_from(data, 'data_point')

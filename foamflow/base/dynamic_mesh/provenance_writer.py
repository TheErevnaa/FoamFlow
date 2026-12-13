"""Reference writer for the extended mesh provenance record (schema v1).

The record schema is documented in ``mesh_provenance.py`` (docstring, item 1).
This module is the writing side: FoamMesh (or any meshing tool) can vendor this
single file to publish a record that ``mesh_provenance.detect_provenance``
matches against the polyMesh on disk.

Pure Python: standard library plus ``foamflow.services.dynamic_mesh.remesh``
(``polymesh_io.read_polymesh`` and ``contracts.mesh_fingerprint``). No Qt, no
CoreDB, no GUI imports. A vendoring project replaces those two imports with its
own polyMesh reader and the same fingerprint function.

Typical use, right after the backend has published the polyMesh::

    write_layer_membership(mesh_dir, per_cell)            # optional
    rec = build_extended_record(case, 'snappyHexMesh', settings, [stl], 'm',
                                bodies, layer_membership='constant/polyMesh/cellLayer')
    assert not validate_record(rec)
    write_record(case, rec)
"""
from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
from typing import Iterable, Optional

SCHEMA_VERSION = 1
RECORD_FILE = Path('foammesh') / 'polymesh_provenance.json'
LAYER_FILE_NAME = 'cellLayer'
BACKENDS = ('snappyHexMesh', 'gmsh')


def _sha256(path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _rel_or_abs(path, case_dir) -> str:
    """Path relative to the case when it lies inside it, else absolute (posix slashes)."""
    p = Path(path)
    if not p.is_absolute():
        p = Path(case_dir) / p
    p = p.resolve()
    try:
        return p.relative_to(Path(case_dir).resolve()).as_posix()
    except ValueError:
        return p.as_posix()


def _body_dicts(bodies) -> list:
    out = []
    for b in bodies or []:
        if isinstance(b, dict):
            name, patches = b.get('name'), b.get('patches')
        else:
            name, patches = getattr(b, 'name', None), getattr(b, 'patches', None)
        out.append({'name': str(name), 'patches': [str(p) for p in (patches or [])]})
    return out


def write_layer_membership(mesh_dir, per_cell, name: str = LAYER_FILE_NAME) -> str:
    """Write one int per cell (-1 = not a layer cell, >=0 = layer index) as an
    ASCII ``labelList`` file in ``mesh_dir``. Returns the file path."""
    values = [int(v) for v in per_cell]
    d = Path(mesh_dir)
    d.mkdir(parents=True, exist_ok=True)
    text = ('FoamFile\n{\n    format      ascii;\n    class       labelList;\n'
            f'    location    "{d.name}";\n    object      {name};\n}}\n\n'
            f'{len(values)}\n(\n' + '\n'.join(str(v) for v in values) + '\n)\n')
    path = d / name
    tmp = path.with_name(path.name + '.tmp')
    tmp.write_text(text, encoding='ascii')
    os.replace(tmp, path)
    return str(path)


def build_extended_record(case_dir, backend, settings, geometry_paths, units, bodies,
                          layer_membership=None, backend_version: str = '',
                          foammesh_version: str = '', exporting_operation: str = '',
                          region: str = '') -> dict:
    """Build the schema-v1 record for the polyMesh now on disk in ``case_dir``.

    ``geometry_paths`` are hashed here (sha256 of the file bytes). ``layer_membership``
    is a labelList file path (stored relative to the case when inside it), or an
    inline sequence of ints, or None. The fingerprint is computed from the polyMesh
    as read back from disk, so it is the key the reader will compute.
    """
    from foamflow.services.dynamic_mesh.remesh.contracts import mesh_fingerprint
    from foamflow.services.dynamic_mesh.remesh.polymesh_io import read_polymesh

    fp = mesh_fingerprint(read_polymesh(case_dir, region))
    geometry = []
    for g in geometry_paths or []:
        p = Path(g) if Path(g).is_absolute() else Path(case_dir) / g
        geometry.append({'path': _rel_or_abs(p, case_dir), 'sha256': _sha256(p)})

    if layer_membership is None:
        lm = None
    elif isinstance(layer_membership, (str, os.PathLike)):
        lm = _rel_or_abs(layer_membership, case_dir)
    else:
        lm = [int(v) for v in layer_membership]

    return {
        'schema_version': SCHEMA_VERSION,
        'backend': str(backend),
        'backend_version': str(backend_version),
        'foammesh_version': str(foammesh_version),
        'polymesh_fingerprint': fp,
        'geometry': geometry,
        'units': str(units or ''),
        'settings': dict(settings or {}),
        'bodies': _body_dicts(bodies),
        'layer_membership': lm,
        'exporting_operation': str(exporting_operation),
    }


def write_record(case_dir, record: dict, root: Optional[str] = None) -> str:
    """Store ``record`` in ``<root or case_dir>/foammesh/polymesh_provenance.json``.

    The file holds ``{"schema_version": 1, "records": [...]}``; a record with
    the same fingerprint replaces the earlier one. Returns the file path.
    """
    target = Path(root or case_dir) / RECORD_FILE
    records = []
    try:
        doc = json.loads(target.read_text(encoding='utf-8'))
        if isinstance(doc, dict) and isinstance(doc.get('records'), list):
            records = [r for r in doc['records'] if isinstance(r, dict)]
    except (OSError, ValueError):
        pass
    fp = record.get('polymesh_fingerprint')
    records = [r for r in records if r.get('polymesh_fingerprint') != fp] + [record]
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + '.tmp')
    tmp.write_text(json.dumps({'schema_version': SCHEMA_VERSION, 'records': records}, indent=1),
                   encoding='utf-8')
    os.replace(tmp, target)
    return str(target)


def validate_record(record) -> list:
    """Return a list of problems with ``record`` (empty list = valid schema v1)."""
    if not isinstance(record, dict):
        return ['record is not a dict']
    errs = []

    def need(key, types, label):
        if key not in record:
            errs.append(f'{key}: missing')
            return False
        value = record[key]
        if not isinstance(value, types) or (isinstance(value, bool) and types is int):
            errs.append(f'{key}: must be {label}')
            return False
        return True

    if need('schema_version', int, 'an int') and record['schema_version'] != SCHEMA_VERSION:
        errs.append(f"schema_version: {record['schema_version']} is not {SCHEMA_VERSION}")
    if need('backend', str, 'a string') and record['backend'] not in BACKENDS:
        errs.append(f"backend: {record['backend']!r} is not one of {', '.join(BACKENDS)}")
    for key in ('backend_version', 'foammesh_version', 'exporting_operation'):
        need(key, str, 'a string')
    if need('polymesh_fingerprint', str, 'a string'):
        fp = record['polymesh_fingerprint']
        if len(fp) != 64 or any(c not in '0123456789abcdef' for c in fp):
            errs.append('polymesh_fingerprint: must be a 64-character lowercase hex sha256')
    if need('geometry', list, 'a list'):
        for i, g in enumerate(record['geometry']):
            if not isinstance(g, dict) or not g.get('path'):
                errs.append(f'geometry[{i}]: needs a path')
                continue
            sha = g.get('sha256')
            if not isinstance(sha, str) or len(sha) != 64 or \
                    any(c not in '0123456789abcdef' for c in sha.lower()):
                errs.append(f'geometry[{i}]: sha256 must be 64 hex characters')
    need('units', str, 'a string')
    need('settings', dict, 'an object')
    if need('bodies', list, 'a list'):
        for i, b in enumerate(record['bodies']):
            if not isinstance(b, dict) or not b.get('name') or not isinstance(b.get('patches'), list) \
                    or not all(isinstance(p, str) and p for p in b['patches']):
                errs.append(f'bodies[{i}]: needs a name and a list of patch names')
    if 'layer_membership' not in record:
        errs.append('layer_membership: missing (use null when unknown)')
    else:
        lm = record['layer_membership']
        if lm is not None and not isinstance(lm, str):
            if not isinstance(lm, list) or not all(isinstance(v, int) and not isinstance(v, bool)
                                                   and v >= -1 for v in lm):
                errs.append('layer_membership: must be null, a path, or a list of ints >= -1')
    return errs

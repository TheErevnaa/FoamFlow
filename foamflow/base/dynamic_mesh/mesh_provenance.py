"""Mesh provenance and remeshability for moving-body local remeshing.

See planning/MOVING_BODY_REMESHING_PLAN.md ("Mesh provenance and backend
selection"). Two separate questions, answered separately:

* ``detect_provenance``: which backend made this mesh, and is there a record
  whose fingerprint equals the polyMesh on disk?
* ``assess_remeshability``: is there enough information to remesh it?

No Qt, no CoreDB. Takes a ``PolyMeshTopology`` as input (it never reads
polyMesh files itself).

Records and where they are read from
------------------------------------
1. FoamMesh extended record (read, never written here). FoamMesh should write
   it to ``<root>/foammesh/polymesh_provenance.json``::

       {"schema_version": 1,
        "records": [ <record>, ... ]}          # a bare <record> dict also accepted

   with, per record::

       schema_version        int   (1)
       backend               'snappyHexMesh' | 'gmsh'
       backend_version       str
       foammesh_version      str
       polymesh_fingerprint  str   foamflow...contracts.mesh_fingerprint(mesh)
                                   of the PUBLISHED polyMesh (this is the key)
       geometry              [{path, sha256}]   path absolute or relative to the case
       units                 str   e.g. 'm', 'mm'
       settings              {...} meshing settings the backend ran with
       bodies                [{name, patches: [...]}]
       layer_membership      path (relative to the case) of a labelList file
                             holding one int per cell, or an inline list of
                             ints; -1 = not a layer cell, >=0 = layer index
       exporting_operation   str   e.g. 'publish', 'export'

   Extended records are also accepted as values inside FoamMesh's existing
   ``<root>/foammesh/provenance.json`` ``records`` map when they carry a
   ``polymesh_fingerprint`` field.

2. FoamMesh legacy records (today): ``foammesh/provenance.json`` is keyed by a
   fingerprint of the .msh / source FILE, and ``foammesh/exports/provenance.json``
   holds a ``mesh_identity`` per export. Neither fingerprints the published
   polyMesh, so they can never prove a match. They are read for evidence
   (route, settings fingerprint, requested layers) and the status is STALE
   ("cannot be tied to this polyMesh").

3. FoamFlow's own record, ``<case>/foamflow/mesh_provenance.json`` (distinct
   from FoamMesh's ``foammesh/`` folder)::

       {"schema_version": 1,
        "records": {<polymesh_fingerprint>: {schema_version, backend, source,
                    polymesh_fingerprint, recorded, + optional geometry, units,
                    settings, bodies, layer_membership}}}

   ``backend`` is 'snappyHexMesh' | 'gmsh' | 'unknown'. FoamFlow's own Gmsh
   import (gmshToFoam) is recorded as 'unknown' with source 'gmshToFoam import'
   (it is not a FoamMesh-published mesh).
"""
from __future__ import annotations

import hashlib
import json
import os
import time
from pathlib import Path
from typing import Iterable, Optional

from foamflow.services.dynamic_mesh.remesh.contracts import (
    BodySpec, EligibilityReport, Generator, MeshProvenance, PolyMeshTopology,
    ProvenanceStatus, Remeshability, RuleResult, mesh_fingerprint)

SCHEMA_VERSION = 1
FOAMFLOW_RECORD = Path('foamflow') / 'mesh_provenance.json'
FOAMMESH_EXTENDED = Path('foammesh') / 'polymesh_provenance.json'
FOAMMESH_LEGACY = Path('foammesh') / 'provenance.json'
FOAMMESH_EXPORTS = Path('foammesh') / 'exports' / 'provenance.json'
_MAX_FOAMFLOW_RECORDS = 20

_BACKEND_TO_GENERATOR = {
    'snappyhexmesh': Generator.SNAPPY, 'snappy': Generator.SNAPPY,
    'gmsh': Generator.GMSH,
}
_SNAPPY_MESH_FILES = ('cellLevel', 'pointLevel', 'level0Edge')


def generator_from_name(name) -> Generator:
    return _BACKEND_TO_GENERATOR.get(str(name or '').strip().lower(), Generator.UNKNOWN)


def _generator_name(generator: Generator) -> str:
    return generator.value


def _read_json(path: Path):
    try:
        return json.loads(path.read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


# --------------------------------------------------------------------------
# Reading records
# --------------------------------------------------------------------------

def _roots(case_dir, foammesh_roots) -> list:
    roots = [Path(case_dir)]
    for r in foammesh_roots or ():
        if r is not None and Path(r) not in roots:
            roots.append(Path(r))
    return roots


def read_foammesh_records(roots: Iterable) -> tuple:
    """Return (extended, legacy): extended records carrying a polymesh
    fingerprint, and legacy records (evidence only)."""
    extended, legacy = [], []
    for root in roots:
        doc = _read_json(Path(root) / FOAMMESH_EXTENDED)
        items = []
        if isinstance(doc, dict):
            if isinstance(doc.get('records'), list):
                items = doc['records']
            elif 'polymesh_fingerprint' in doc:
                items = [doc]
        extended.extend(r for r in items if isinstance(r, dict))

        doc = _read_json(Path(root) / FOAMMESH_LEGACY)
        if isinstance(doc, dict) and isinstance(doc.get('records'), dict):
            for rec in doc['records'].values():
                if not isinstance(rec, dict):
                    continue
                if rec.get('polymesh_fingerprint'):
                    extended.append(rec)
                else:
                    legacy.append(rec)

        doc = _read_json(Path(root) / FOAMMESH_EXPORTS)
        if isinstance(doc, dict) and isinstance(doc.get('exports'), list):
            legacy.extend({'export': e} for e in doc['exports'] if isinstance(e, dict))
    return extended, legacy


def read_foamflow_records(case_dir) -> list:
    doc = _read_json(Path(case_dir) / FOAMFLOW_RECORD)
    if not isinstance(doc, dict) or not isinstance(doc.get('records'), dict):
        return []
    return [r for r in doc['records'].values() if isinstance(r, dict)]


def write_foamflow_record(case_dir, mesh: PolyMeshTopology, generator: Generator,
                          source: str, *, geometry=None, units=None, settings=None,
                          bodies=None, layer_membership=None) -> dict:
    """Store FoamFlow's record for the mesh now on disk and return it.

    The record is keyed by the mesh fingerprint; a second write for the same
    mesh replaces the first. Optional fields (geometry, units, settings,
    bodies, layer_membership) follow the extended schema.
    """
    fp = mesh_fingerprint(mesh)
    record = {
        'schema_version': SCHEMA_VERSION,
        'backend': _generator_name(generator),
        'source': str(source),
        'polymesh_fingerprint': fp,
        'recorded': time.strftime('%Y-%m-%dT%H:%M:%S'),
    }
    for key, value in (('geometry', geometry), ('units', units), ('settings', settings),
                       ('bodies', bodies), ('layer_membership', layer_membership)):
        if value is not None:
            record[key] = value
    target = Path(case_dir) / FOAMFLOW_RECORD
    doc = _read_json(target)
    records = doc.get('records') if isinstance(doc, dict) and isinstance(doc.get('records'), dict) else {}
    records.pop(fp, None)
    records[fp] = record
    while len(records) > _MAX_FOAMFLOW_RECORDS:
        records.pop(next(iter(records)))
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp = target.with_name(target.name + '.tmp')
    tmp.write_text(json.dumps({'schema_version': SCHEMA_VERSION, 'records': records},
                              indent=1, sort_keys=False), encoding='utf-8')
    os.replace(tmp, target)
    return record


# --------------------------------------------------------------------------
# Provenance
# --------------------------------------------------------------------------

def _clues(case_dir) -> tuple:
    """(snappy mesh-level files found, snappyHexMeshDict present)."""
    case = Path(case_dir)
    found = []
    for name in _SNAPPY_MESH_FILES:
        for sub in (Path('constant') / 'polyMesh', Path('constant')):
            if (case / sub / name).is_file():
                found.append(name)
                break
    return found, (case / 'system' / 'snappyHexMeshDict').is_file()


def _legacy_evidence(legacy: list) -> list:
    out = []
    for rec in legacy:
        if 'export' in rec:
            e = rec['export']
            out.append(f"FoamMesh export record ({e.get('operation', '?')}) identifies the "
                       f"mesh by an export identity, not a polyMesh fingerprint")
        else:
            bits = [f"route={rec.get('route')}"]
            if rec.get('settings_fingerprint'):
                bits.append(f"settings={rec['settings_fingerprint']}")
            if rec.get('requested_layers') is not None:
                bits.append(f"requested_layers={rec['requested_layers']}")
            out.append('FoamMesh legacy record (' + ', '.join(bits)
                       + ') is keyed by the mesh source file, not this polyMesh')
    return out


def detect_provenance(case_dir, mesh: PolyMeshTopology, foammesh_roots=()) -> MeshProvenance:
    fp = mesh_fingerprint(mesh)
    extended, legacy = read_foammesh_records(_roots(case_dir, foammesh_roots))
    own = read_foamflow_records(case_dir)

    for rec in extended:
        if rec.get('polymesh_fingerprint') == fp:
            gen = generator_from_name(rec.get('backend'))
            return MeshProvenance(
                gen, ProvenanceStatus.MATCHED, fp, dict(rec),
                [f"FoamMesh record matches the polyMesh (backend {rec.get('backend')}, "
                 f"foammesh {rec.get('foammesh_version', '?')})"])
    for rec in own:
        if rec.get('polymesh_fingerprint') == fp:
            gen = generator_from_name(rec.get('backend'))
            return MeshProvenance(
                gen, ProvenanceStatus.MATCHED, fp, dict(rec),
                [f"FoamFlow record matches the polyMesh (source: {rec.get('source', '?')})"])

    evidence = []
    clue_files, has_dict = _clues(case_dir)
    if clue_files:
        evidence.append('polyMesh holds ' + ', '.join(clue_files) + ' (snappyHexMesh output files)')
    if has_dict:
        evidence.append('system/snappyHexMeshDict is present')

    if extended or own or legacy:
        n = len(extended) + len(own)
        if n:
            head = (f'WARNING: {n} provenance record(s) found but none matches this polyMesh '
                    f'(mesh replaced, transformed or copied since); records ignored')
        else:
            head = ('WARNING: only FoamMesh legacy records found; they cannot be tied to '
                    'this polyMesh and are ignored')
        evidence = [head] + _legacy_evidence(legacy) + evidence
        status = ProvenanceStatus.STALE
    else:
        status = ProvenanceStatus.MISSING
        evidence.insert(0, 'no provenance record found')

    generator = Generator.UNKNOWN
    if len(clue_files) >= 2:
        generator = Generator.SNAPPY
        evidence.append('likely snappyHexMesh (supporting clues only; not verified by a record)')
    return MeshProvenance(generator, status, fp, {}, evidence)


# --------------------------------------------------------------------------
# Remeshability
# --------------------------------------------------------------------------

def _sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, 'rb') as f:
        for chunk in iter(lambda: f.read(1 << 20), b''):
            h.update(chunk)
    return h.hexdigest()


def _check_geometry(record: dict, case_dir) -> tuple:
    """(passed, detail, missing items)."""
    geo = record.get('geometry')
    if not geo:
        return False, 'no geometry references recorded', ['geometry files (path and sha256)']
    missing = []
    for g in geo:
        path = g.get('path') if isinstance(g, dict) else None
        want = (g.get('sha256') if isinstance(g, dict) else None) or ''
        if not path:
            missing.append('geometry entry without a path')
            continue
        p = Path(path)
        if not p.is_absolute():
            p = Path(case_dir) / p
        if not p.is_file():
            missing.append(f'geometry file {path} (not found)')
        elif not want:
            missing.append(f'geometry file {path} (no sha256 recorded)')
        elif _sha256(p).lower() != str(want).lower():
            missing.append(f'geometry file {path} (content differs from recorded hash)')
    if missing:
        return False, 'geometry references do not resolve', missing
    return True, f'{len(geo)} geometry file(s) found and hashes match', []


# Scope decisions 2026-10-29 and 2026-11-02 (planning/remesh_p0/SCOPE_AND_OPEN_ITEMS.md): moving-body
# remeshing supports snappyHexMesh / blockMesh meshes only; Gmsh is retired for remeshing until that
# pipeline is complete.
UNSUPPORTED_GENERATORS = frozenset({Generator.GMSH})
UNSUPPORTED_GENERATOR_NOTE = ('moving-body remeshing supports snappyHexMesh and blockMesh meshes only; '
                              'Gmsh-made meshes are retired for remeshing')
UNSUPPORTED_GENERATOR_MISSING = 'a snappyHexMesh or blockMesh mesh (Gmsh-made meshes are retired for remeshing)'


def _layer_data_present(record: dict, case_dir) -> bool:
    lm = record.get('layer_membership')
    if lm is None or lm == '' or lm == []:
        return False
    if isinstance(lm, (list, tuple)):
        return True
    p = Path(str(lm))
    if not p.is_absolute():
        p = Path(case_dir) / p
    return p.is_file()


def assess_remeshability(provenance: MeshProvenance, case_dir, bodies,
                         layer_source: Optional[str] = None, layer_note: str = '') -> EligibilityReport:
    record = provenance.record if provenance.status is ProvenanceStatus.MATCHED else {}
    gen = provenance.generator
    rules, missing = [], []

    # generator / provenance (informational; never blocks on its own)
    if provenance.status is ProvenanceStatus.MATCHED:
        detail = f'record matches the mesh; generator {gen.value}'
    else:
        detail = (f'provenance {provenance.status.value}; generator {gen.value}; the mesh is '
                  f'remeshable only if geometry and settings are supplied')
    rules.append(RuleResult('provenance.generator', gen is not Generator.UNKNOWN, detail))

    # scope: snappyHexMesh pipeline only for now (a Gmsh-made mesh is ineligible)
    if gen in UNSUPPORTED_GENERATORS:
        rules.append(RuleResult('remesh.backend.supported', False, UNSUPPORTED_GENERATOR_NOTE))
        missing.append(UNSUPPORTED_GENERATOR_MISSING)
    else:
        rules.append(RuleResult('remesh.backend.supported', True,
                                'snappyHexMesh pipeline' if gen is Generator.SNAPPY
                                else 'generator unknown; the region is rebuilt with snappyHexMesh'))

    ok, detail, miss = _check_geometry(record, case_dir)
    rules.append(RuleResult('remesh.geometry', ok, detail))
    missing += miss

    units_ok = bool(record.get('units'))
    rules.append(RuleResult('remesh.units', units_ok,
                            'units recorded' if units_ok else 'units not recorded'))
    if not units_ok:
        missing.append('units')

    settings_ok = bool(record.get('settings'))
    rules.append(RuleResult('remesh.settings', settings_ok,
                            'meshing settings recorded' if settings_ok
                            else 'meshing settings not recorded'))
    if not settings_ok:
        missing.append('meshing settings')

    bodies = list(bodies or [])
    bodies_ok = bool(bodies) and all(getattr(b, 'patches', None) for b in bodies)
    detail = 'bodies identified' if bodies_ok else 'no moving body with patches identified'
    rec_patches = {p for b in record.get('bodies') or [] if isinstance(b, dict)
                   for p in b.get('patches', [])}
    if bodies_ok and rec_patches:
        stray = sorted({p for b in bodies for p in b.patches} - rec_patches)
        if stray:
            bodies_ok = False
            detail = 'body patches not in the mesh record: ' + ', '.join(stray)
    rules.append(RuleResult('remesh.bodies', bodies_ok, detail))
    if not bodies_ok:
        missing.append('body identities (patches of each moving body)')

    layers_ok = _layer_data_present(record, case_dir)
    if layer_source is not None:          # what zone building actually used
        layers_ok = layer_source == 'recorded'
    rules.append(RuleResult('remesh.layers', layers_ok,
                            'per-cell layer membership recorded' if layers_ok
                            else (layer_note or 'layer membership missing (will be reconstructed '
                                  'from geometry)')))

    if missing:
        rem = Remeshability.INELIGIBLE
    elif layers_ok:
        rem = Remeshability.ELIGIBLE
    else:
        rem = Remeshability.ELIGIBLE_RECONSTRUCTED
    return EligibilityReport(rem, gen, rules, missing)

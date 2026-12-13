# -*- coding: utf-8 -*-
"""Import of a FoamMesh file (.foammesh), FoamFlow's side of the hand-off (HO3 G2, G8, G9).

Pure: no Qt and no project import, so the command layer and the tests use it
without a window.

The import, in the order the window runs it:

1. ``stage(path)``: the file is opened and checked by the reader
   (``foamflow.openfoam.polymesh.foammesh_file``, HO3 G1) and its OpenFOAM mesh is
   unpacked into a staging folder OUTSIDE the project, each file checked against
   ``mesh.files``. A file the reader refuses, or one whose mesh is SU2, is refused
   here, before the project is touched (``FoamMeshImportRefused``).
2. The staged ``constant/`` holds ``foammesh_handoff.json`` (the file's manifest),
   so the folder import (``MeshManager.importMeshFiles``) copies it into the case
   exactly as it copies a FoamMesh folder export: the mesh into
   ``<project>/case/constant/`` and the accepted manifest beside it.
3. ``keepSource``: the unchanged .foammesh is copied into the case
   (``case/foammesh_source.foammesh``) so the project can be re-imported or handed on.
4. The mesh loads through the existing path (``PolyMeshLoader.loadMesh``).
5. ``buildSummary`` / ``writeSummary``: the import summary (G9), kept in
   ``case/constant/foamflow_import_summary.json`` so the person can open it again.

The reader is lane A's module; until it is in this build ``stage`` refuses with
``READER_MISSING`` (the import is guarded, nothing else changes).
"""
from __future__ import annotations

import datetime
import json
import logging
import os
import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Callable, Iterable, List, Optional

logger = logging.getLogger(__name__)

SUFFIX = '.foammesh'
FORMAT_LABEL = 'FoamMesh file (.foammesh)'

#: G2: the exact sentence for a file whose mesh is SU2 (user, 2026-12-06)
SU2_MESSAGE = ('This file holds an SU2 mesh. Open it in SU2Flow, or export the OpenFOAM mesh '
               'from FoamMesh')
READER_MISSING = 'This FoamFlow cannot read .foammesh files: the FoamMesh file reader is not installed.'
NO_OPENFOAM_MESH = 'This .foammesh holds no OpenFOAM mesh (no constant/ folder was unpacked).'

SOURCE_FILE_NAME = 'foammesh_source.foammesh'           # in <project>/case/
SUMMARY_FILE_NAME = 'foamflow_import_summary.json'      # in <project>/case/constant/
HANDOFF_FILE_NAME = 'foammesh_handoff.json'             # foammesh_handoff.HANDOFF_FILE_NAME
SUMMARY_VERSION = 1
STAGING_PREFIX = 'foamflow-foammesh-'


class FoamMeshImportRefused(Exception):
    """The file cannot be imported; ``reason`` is the sentence the person reads."""

    def __init__(self, reason: str, code: str = 'refused'):
        super().__init__(reason)
        self.reason = reason
        self.code = code


def isFoamMeshPath(path) -> bool:
    try:
        return Path(str(path)).suffix.lower() == SUFFIX
    except (TypeError, ValueError):
        return False


# --------------------------------------------------------------------------- the reader (lane A)
def _readerModule():
    """Lane A's reader, or None while it is not in this build (guarded import)."""
    try:
        from foamflow.openfoam.polymesh import foammesh_file
    except ImportError:
        logger.warning('foamflow.openfoam.polymesh.foammesh_file is not available', exc_info=True)
        return None
    return foammesh_file


def _defaultOpener() -> Callable:
    reader = _readerModule()
    if reader is None:
        raise FoamMeshImportRefused(READER_MISSING, code='reader_missing')
    return reader.open_foammesh


def _readerError(exc) -> Optional[str]:
    """The user-facing reason of the reader's FoamMeshFileError, else None."""
    reader = _readerModule()
    errorType = getattr(reader, 'FoamMeshFileError', None) if reader is not None else None
    if errorType is not None and isinstance(exc, errorType):
        return str(getattr(exc, 'reason', '') or exc)
    if type(exc).__name__ == 'FoamMeshFileError':      # a reader given by the caller (tests)
        return str(getattr(exc, 'reason', '') or exc)
    return None


def _open(path, opener):
    opener = opener or _defaultOpener()
    try:
        return opener(Path(path))
    except FoamMeshImportRefused:
        raise
    except Exception as exc:  # noqa: BLE001 - every failure to open is a refusal with its reason
        reason = _readerError(exc)
        if reason is None:
            if isinstance(exc, OSError):
                reason = f'The file could not be read: {exc.strerror or exc}'
            else:
                raise
        raise FoamMeshImportRefused(reason, code='file_refused') from exc


def _checkRoot(opened):
    root = str(getattr(opened, 'mesh_root', '') or '').lower()
    if root == 'su2':
        raise FoamMeshImportRefused(SU2_MESSAGE, code='su2_mesh')
    if root != 'openfoam':
        raise FoamMeshImportRefused(f'This .foammesh holds a mesh of kind "{root}"; FoamFlow reads '
                                    'OpenFOAM meshes only.', code='unknown_mesh_root')


def inspectFile(path, opener=None) -> dict:
    """Open and check the file without unpacking it: what it holds, or ``FoamMeshImportRefused``."""
    opened = _open(path, opener)
    try:
        _checkRoot(opened)
        manifest = dict(opened.manifest or {})
        provenance = dict(opened.provenance or {}) if opened.provenance else None
        return {'path': str(path), 'mesh_root': 'openfoam', 'flags': int(getattr(opened, 'flags', 0) or 0),
                'producer': _producer(manifest, provenance), 'route': _route(manifest, provenance),
                'regions': _regions(manifest), 'provenance': provenance}
    finally:
        _close(opened)


def _close(opened):
    close = getattr(opened, 'close', None)
    if callable(close):
        try:
            close()
        except Exception:  # noqa: BLE001
            logger.debug('closing the .foammesh failed', exc_info=True)


# --------------------------------------------------------------------------- staging
@dataclass
class StagedFoamMesh:
    """A checked .foammesh unpacked into a staging folder outside the project."""
    source: Path
    staging: Path
    manifest: dict
    provenance: Optional[dict] = None
    quality: dict = field(default_factory=dict)
    written: List[str] = field(default_factory=list)

    @property
    def constantPath(self) -> Path:
        return self.staging / 'constant'

    @property
    def regionCount(self) -> int:
        return len(_regions(self.manifest))

    def cleanup(self) -> None:
        shutil.rmtree(self.staging, ignore_errors=True)


def stage(path, opener=None, stagingParent=None) -> StagedFoamMesh:
    """Check the file and unpack its OpenFOAM mesh into a new staging folder.

    Raises ``FoamMeshImportRefused`` (and leaves nothing behind) when the reader
    refuses the file, when the mesh is SU2, or when nothing was unpacked. The
    project is not touched here."""
    path = Path(path)
    opened = _open(path, opener)
    staging = None
    try:
        _checkRoot(opened)
        staging = Path(tempfile.mkdtemp(prefix=STAGING_PREFIX, dir=stagingParent))
        try:
            written = list(opened.extract_openfoam(staging) or [])
        except FoamMeshImportRefused:
            raise
        except Exception as exc:  # noqa: BLE001
            reason = _readerError(exc)
            if reason is None:
                if isinstance(exc, OSError):
                    reason = f'The mesh could not be unpacked: {exc.strerror or exc}'
                else:
                    raise
            raise FoamMeshImportRefused(reason, code='file_refused') from exc
        constant = staging / 'constant'
        if not constant.is_dir():
            raise FoamMeshImportRefused(NO_OPENFOAM_MESH, code='no_mesh')
        manifest = dict(opened.manifest or {})
        provenance = dict(opened.provenance) if getattr(opened, 'provenance', None) else None
        quality = {}
        for which in ('checkMesh', 'layers'):
            try:
                quality[which] = opened.quality(which)
            except Exception:  # noqa: BLE001 - a missing quality file is "not measured"
                quality[which] = None
        # The accepted-manifest store of the folder import: constant/foammesh_handoff.json
        with open(constant / HANDOFF_FILE_NAME, 'w', encoding='utf-8') as f:
            json.dump(manifest, f, indent=2)
        return StagedFoamMesh(source=path, staging=staging, manifest=manifest, provenance=provenance,
                              quality=quality, written=written)
    except BaseException:
        if staging is not None:
            shutil.rmtree(staging, ignore_errors=True)
        raise
    finally:
        _close(opened)


def keepSource(source, caseRoot) -> Path:
    """Copy the unchanged .foammesh into the case (byte for byte, replaced atomically)."""
    caseRoot = Path(caseRoot)
    caseRoot.mkdir(parents=True, exist_ok=True)
    target = caseRoot / SOURCE_FILE_NAME
    tmp = caseRoot / (SOURCE_FILE_NAME + '.tmp')
    shutil.copyfile(source, tmp)
    os.replace(tmp, target)
    return target


# --------------------------------------------------------------------------- the summary (G9)
def _producer(manifest: dict, provenance: Optional[dict]) -> dict:
    p = manifest.get('producer') or {}
    prov = provenance or {}
    return {'application': str(prov.get('application') or p.get('application') or p.get('name') or 'FoamMesh'),
            'version': str(prov.get('version') or p.get('version') or ''),
            'exportedAt': str(prov.get('exportedAt') or p.get('exportedAt') or '')}


def _route(manifest: dict, provenance: Optional[dict]) -> str:
    return str(manifest.get('route') or (provenance or {}).get('route') or '')


def _num(value):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) else None


def _regions(manifest: dict) -> list:
    out = []
    for r in manifest.get('regions') or []:
        if not isinstance(r, dict):
            continue
        fs = str(r.get('fluidSolid') or r.get('regionType') or 'unknown')
        counts = r.get('counts') if isinstance(r.get('counts'), dict) else {}
        out.append({'name': str(r.get('name', '')),
                    'fluidSolid': fs if fs in ('fluid', 'solid') else 'unknown',
                    'cells': _num(counts.get('cells'))})
    return out


def _meshCounts(manifest: dict) -> Optional[dict]:
    details = manifest.get('meshDetails') if isinstance(manifest.get('meshDetails'), dict) else {}
    counts = details.get('counts') if isinstance(details.get('counts'), dict) else None
    if not counts:
        return None
    return {k: _num(counts.get(k)) for k in ('points', 'faces', 'internalFaces', 'cells')}


def _label(item: dict, *keys) -> str:
    for k in keys:
        v = item.get(k)
        if v:
            return str(v)
    return '?'


def _checkFailed(item) -> Optional[str]:
    """FoamMesh's reason when an item's own ``check`` failed, else None (G3)."""
    check = item.get('check') if isinstance(item, dict) else None
    if check is None:
        return None
    if isinstance(check, str):
        return '' if check == 'failed' else None
    if isinstance(check, dict) and str(check.get('status', '')).lower() == 'failed':
        return str(check.get('reason') or check.get('message') or '')
    return None


def _leftForPerson(manifest: dict) -> list:
    setup = manifest.get('setup') if isinstance(manifest.get('setup'), dict) else {}
    left = []
    for part in setup.get('rotatingParts') or []:
        if isinstance(part, dict):
            left.append(f'Rotating part "{_label(part, "name", "id")}": the speed and direction of rotation, '
                        'and MRF or sliding mesh')
    jumps = {}
    for j in setup.get('jumpSurfaces') or []:
        if isinstance(j, dict):
            jumps[_label(j, 'surface')] = str(j.get('kind') or '')
    for rel in manifest.get('relations') or []:
        if isinstance(rel, dict) and rel.get('kind') == 'jump':
            jumps.setdefault(_label(rel, 'name', 'id'), str(rel.get('jumpKind') or ''))
    for name, kind in jumps.items():
        if kind == 'porous':
            left.append(f'Porous jump "{name}": the porous coefficients and thickness')
        elif kind == 'fan':
            left.append(f'Fan "{name}": the pressure jump or fan curve')
        else:
            left.append(f'Jump surface "{name}": its values')
    for r in _regions(manifest):
        left.append(f'Region "{r["name"]}": its material (FoamFlow\'s materials decide)')
    left.append('Boundary-condition values (velocity, pressure, temperature, ...) of each boundary')
    left.append('Gravity, and the models of the case')
    return left


def _problems(manifest: dict):
    failed, unresolved = [], []
    validation = manifest.get('validation') if isinstance(manifest.get('validation'), dict) else {}
    for f in validation.get('failures') or []:
        if isinstance(f, dict):
            failed.append({'item': str(f.get('code') or 'validation'), 'reason': str(f.get('message') or '')})
    for u in validation.get('unresolved') or []:
        if isinstance(u, dict):
            name = _label(u, 'surface', 'name', 'relation', 'patchUuid')
            kind = 'relation' if 'relation' in u else 'surface'
            unresolved.append({'item': f'{kind} {name}', 'reason': str(u.get('reason') or '')})
    for u in manifest.get('unsupported') or []:
        if isinstance(u, dict):
            unresolved.append({'item': _label(u, 'name', 'kind', 'type'),
                               'reason': str(u.get('reason') or u.get('message') or 'not supported')})
    for rel in manifest.get('relations') or []:
        if not isinstance(rel, dict):
            continue
        state = str(rel.get('verification') or '')
        name = f'relation {_label(rel, "name", "id")}'
        if state == 'failed':
            failed.append({'item': name, 'reason': str(rel.get('verificationReason') or '')})
        elif state == 'notChecked':
            unresolved.append({'item': name, 'reason': str(rel.get('verificationReason') or 'not checked')})
    setup = manifest.get('setup') if isinstance(manifest.get('setup'), dict) else {}
    for key, items in setup.items():
        if not isinstance(items, list):
            continue
        for item in items:
            reason = _checkFailed(item)
            if reason is not None:
                failed.append({'item': f'{key}: {_label(item, "name", "id", "surface", "region")}',
                               'reason': reason or 'FoamMesh gave no reason'})
    return failed, unresolved


def _notes(manifest: dict, extra: Iterable[str]) -> list:
    notes = []
    details = manifest.get('meshDetails') if isinstance(manifest.get('meshDetails'), dict) else {}
    notes.extend(str(n) for n in details.get('notes') or [])
    for r in manifest.get('regions') or []:
        if isinstance(r, dict):
            notes.extend(f'{r.get("name", "")}: {n}' for n in r.get('notes') or [])
    validation = manifest.get('validation') if isinstance(manifest.get('validation'), dict) else {}
    notes.extend(str(w) for w in validation.get('warnings') or [])
    notes.extend(str(n) for n in extra or [] if n)
    return notes


def _filledByPage(record) -> list:
    """What was filled, by page, from lane B's record of filled values; empty without one.

    The record offers ``by_page()`` -> ``{page: count}`` (or ``summary_by_page()``)."""
    if record is None:
        return []
    for name in ('by_page', 'summary_by_page'):
        fn = getattr(record, name, None)
        if callable(fn):
            try:
                pages = fn() or {}
            except Exception:  # noqa: BLE001
                logger.warning('the record of filled values could not be summarised', exc_info=True)
                return []
            return [{'page': str(p), 'count': int(c)} for p, c in pages.items() if int(c or 0) > 0]
    return []


def _foamcad(provenance: Optional[dict]) -> Optional[dict]:
    fc = (provenance or {}).get('foamcad')
    if not isinstance(fc, dict) or not fc:
        return None
    return {'name': str(fc.get('name') or fc.get('file') or ''), 'revision': str(fc.get('revision') or ''),
            'checksum': str(fc.get('checksum') or fc.get('sha256') or '')}


def buildSummary(manifest: dict, provenance: Optional[dict] = None, *, sourceName: str = '',
                 record=None, notes: Iterable[str] = (), importedAt: Optional[str] = None) -> dict:
    """The import summary (G9) as plain data."""
    manifest = manifest or {}
    failed, unresolved = _problems(manifest)
    export = manifest.get('export') if isinstance(manifest.get('export'), dict) else {}
    return {
        'version': SUMMARY_VERSION,
        'source': {'file': sourceName, 'kept': SOURCE_FILE_NAME,
                   'importedAt': importedAt or datetime.datetime.now().isoformat(timespec='seconds')},
        'producer': _producer(manifest, provenance),
        'route': _route(manifest, provenance),
        'mesh': {'counts': _meshCounts(manifest), 'dimensionality': export.get('dimensionality'),
                 'revision': str((manifest.get('mesh') or {}).get('revision') or
                                 (provenance or {}).get('meshRevision') or '')},
        'regions': _regions(manifest),
        'filled': _filledByPage(record),
        'leftForPerson': _leftForPerson(manifest),
        'failed': failed,
        'unresolved': unresolved,
        'notes': _notes(manifest, notes),
        'foamcad': _foamcad(provenance),
    }


def writeSummary(constantPath, summary: dict) -> Path:
    path = Path(constantPath) / SUMMARY_FILE_NAME
    tmp = path.with_name(path.name + '.tmp')
    with open(tmp, 'w', encoding='utf-8') as f:
        json.dump(summary, f, indent=2)
    os.replace(tmp, path)
    return path


def loadSummary(constantPath) -> Optional[dict]:
    path = Path(constantPath) / SUMMARY_FILE_NAME
    if not path.is_file():
        return None
    try:
        with open(path, 'r', encoding='utf-8') as f:
            data = json.load(f)
    except (OSError, ValueError):
        logger.warning('import summary %s could not be read', path, exc_info=True)
        return None
    return data if isinstance(data, dict) else None


def summaryLines(summary: dict) -> list:
    """The summary as plain text lines (the API's messages; the dialog groups the same data)."""
    s = summary or {}
    p = s.get('producer') or {}
    lines = [f'Producer: {p.get("application", "")} {p.get("version", "")}'.rstrip(),
             f'Route: {s.get("route") or "not given"}']
    counts = (s.get('mesh') or {}).get('counts')
    if counts:
        lines.append('Mesh: ' + ', '.join(f'{k} {v}' for k, v in counts.items() if v is not None))
    else:
        lines.append('Mesh: counts not measured by FoamMesh')
    for r in s.get('regions') or []:
        lines.append(f'Region {r.get("name") or "(single region)"}: {r.get("fluidSolid")}')
    filled = s.get('filled') or []
    lines.append('Filled: ' + (', '.join(f'{f["page"]} {f["count"]}' for f in filled) if filled else 'nothing yet'))
    for item in s.get('leftForPerson') or []:
        lines.append(f'Left for you: {item}')
    for item in s.get('failed') or []:
        lines.append(f'Failed in FoamMesh: {item["item"]}: {item["reason"]}')
    for item in s.get('unresolved') or []:
        lines.append(f'Unresolved in FoamMesh: {item["item"]}: {item["reason"]}')
    fc = s.get('foamcad')
    if fc:
        lines.append(f'From FoamCAD: {fc.get("name")} revision {fc.get("revision") or "?"}')
    if s.get('reimport'):
        from foamflow.mesh.foammesh_reimport import reportLines
        lines.append("Re-imported: your settings followed FoamMesh's ids")
        lines.extend(reportLines(s['reimport']))
    return lines


# ------------------------------------------------- HO3 wave 3 lane W3A (G5 set-up fills; module tail)
# The summary lists the set-up block's rotating parts (zone, centre, axis; not switched on), the domain
# (reference length and area filled, flow and up axes offered, the blockage ratio shown) and the
# surfaces measured (base/boundary/handoff_setup.py summaryOf). Appended so no cited line moves.
_buildSummary_noSetup = buildSummary
_summaryLines_noSetup = summaryLines


def _buildSummary_with_setup(manifest: dict, provenance: Optional[dict] = None, **kwargs) -> dict:
    summary = _buildSummary_noSetup(manifest, provenance, **kwargs)
    try:
        from foamflow.base.boundary import handoff_setup
        setup = handoff_setup.summaryOf(manifest or {})
    except Exception:  # noqa: BLE001 - the set-up part is optional
        logger.warning('set-up part of the import summary not built', exc_info=True)
        setup = None
    if setup:
        summary['setup'] = setup
    return summary


def _summaryLines_with_setup(summary: dict) -> list:
    lines = _summaryLines_noSetup(summary)
    from foamflow.base.boundary import handoff_setup
    return lines + handoff_setup.summaryLines((summary or {}).get('setup'))


_buildSummary_with_setup.__wrapped__ = _buildSummary_noSetup
_summaryLines_with_setup.__wrapped__ = _summaryLines_noSetup
buildSummary = _buildSummary_with_setup
summaryLines = _summaryLines_with_setup


# ------------------------------------------------- HO3 wave 3 lane W3B (G9 for the W3B fills; module tail)
# The summary's W3B part (key ``w3b``): each fan and porous-jump surface with what was filled (the type
# on both patches, the porous length from the thickness) and what is left (the pressure jump or fan
# curve; the coefficients); each region's carried material, selected or not (FoamFlow's materials
# decide, Q-F4); the porous zones; the bodies whose mass, centre and inertia are offered as rigid-body
# inputs; and the imported datums by name. "Left for you" lines for jump surfaces and region materials
# are rewritten from this (the plain lines above knew neither the pairing nor the selection).
_buildSummary_noW3B = buildSummary


def _w3bPart(manifest: dict, record=None) -> dict:
    from foamflow.base.boundary import handoff_datums, handoff_jumps, handoff_regions
    from foamflow.openfoam.polymesh.foammesh_handoff import Handoff
    h = Handoff(manifest)
    filledLength, filledMaterial = set(), {}
    if record is not None:
        for sid in record.stableIds():
            t = record.target(sid) or {}
            if record.has(sid, handoff_jumps.FIELD_POROUS_LENGTH):
                filledLength.add((t.get('region', ''), t.get('name')))
            if record.has(sid, handoff_regions.FIELD_MATERIAL):
                filledMaterial[t.get('region', '')] = t.get('material') or record.file_value(
                    sid, handoff_regions.FIELD_MATERIAL)
    jumps = []
    for j in handoff_jumps.jumpSurfaces(h):
        sides = [f'{r}/{n}' if r else n for r, n in j['sides']]
        jumps.append({'name': j['name'], 'kind': j['kind'], 'patches': sides, 'relation': j['relation'],
                      'paired': j['paired'], 'failed': j['failed'], 'reason': j['reason'],
                      'thickness': j['thickness'], 'normal': j['normal'],
                      'lengthFilled': any(tuple(s) in filledLength for s in j['sides'])})
    materials = []
    for rname in h.regionNames():
        name = handoff_regions.carriedMaterial(h, rname)
        if name:
            materials.append({'region': rname, 'carried': name, 'selected': rname in filledMaterial})
    return {'jumpSurfaces': jumps, 'materials': materials,
            'porousZones': handoff_regions.porousZones(h),
            'bodies': handoff_regions.bodies(h),
            'datums': [{'name': d.name, 'kind': d.kind} for d in handoff_datums.datumsOf(h)],
            'datumsSkipped': handoff_datums.skippedDatums(h)}


def _w3bLeft(part: dict, regions: list) -> list:
    left = []
    for j in part['jumpSurfaces']:
        if j['failed']:
            continue
        if j['kind'] == 'porous':
            what = 'the Darcy and inertial coefficients' + ('' if j['lengthFilled'] else ' and the length')
            left.append(f'Porous jump "{j["name"]}": {what}')
        elif j['kind'] == 'fan':
            left.append(f'Fan "{j["name"]}": the pressure jump or fan curve, and its direction along the normal')
        else:
            left.append(f'Jump surface "{j["name"]}": its kind and values')
    selected = {m['region'] for m in part['materials'] if m['selected']}
    for r in regions:
        rname = '' if r.get('name') in ('region0', '') else r.get('name')
        if rname in selected:
            continue
        carried = next((m['carried'] for m in part['materials'] if m['region'] == rname), None)
        left.append(f'Region "{r["name"]}": its material' + (
            f' (the file names "{carried}"; FoamFlow\'s materials have none of that name)' if carried else
            " (FoamFlow's materials decide)"))
    for z in part['porousZones']:
        left.append(f'Porous zone "{z["zone"]}": choose Porous on Cell Zones and enter its coefficients')
    return left


def _buildSummary_W3B(manifest: dict, provenance: Optional[dict] = None, *, sourceName: str = '',
                      record=None, notes: Iterable[str] = (), importedAt: Optional[str] = None) -> dict:
    summary = _buildSummary_noW3B(manifest, provenance, sourceName=sourceName, record=record, notes=notes,
                                  importedAt=importedAt)
    try:
        part = _w3bPart(manifest or {}, record)
    except Exception:  # noqa: BLE001 - the rest of the summary stands
        logger.warning('W3B part of the import summary not built', exc_info=True)
        return summary
    summary['w3b'] = part
    plain = ('Porous jump "', 'Fan "', 'Jump surface "', 'Region "')
    kept = [line for line in summary.get('leftForPerson') or [] if not str(line).startswith(plain)]
    extra = _w3bLeft(part, summary.get('regions') or [])
    # the jump and region lines go where the plain ones were: after the rotating parts
    split = next((i for i, line in enumerate(kept) if not str(line).startswith('Rotating part "')), len(kept))
    summary['leftForPerson'] = kept[:split] + extra + kept[split:]
    return summary


_buildSummary_W3B.__wrapped__ = _buildSummary_noW3B
buildSummary = _buildSummary_W3B

_summaryLines_noW3B = summaryLines


def _summaryLines_W3B(summary: dict) -> list:
    lines = _summaryLines_noW3B(summary)
    part = (summary or {}).get('w3b') or {}
    for j in part.get('jumpSurfaces') or []:
        kind = {'fan': 'Fan', 'porous': 'Porous jump'}.get(j.get('kind'), 'Jump surface')
        if j.get('failed'):
            continue
        state = 'arrived coupled; type set on both patches' if j.get('paired') else 'not paired in the mesh'
        if j.get('lengthFilled'):
            state += f'; length {j.get("thickness")} from the file'
        lines.append(f'{kind} {j.get("name")}: {", ".join(j.get("patches") or [])} ({state})')
    for m in part.get('materials') or []:
        where = m.get('region') or 'region0'
        lines.append(f'Material of {where}: "{m.get("carried")}" ' + (
            "selected from FoamFlow's materials" if m.get('selected') else
            "named by the file; FoamFlow's materials have none of that name, the default stays"))
    for z in part.get('porousZones') or []:
        lines.append(f'Porous zone: {z.get("zone")}' + (f' in {z["region"]}' if z.get('region') else ''))
    for b in part.get('bodies') or []:
        lines.append(f'Body {b.get("name")}: mass {b.get("mass")} offered as rigid-body inputs')
    datums = part.get('datums') or []
    if datums:
        lines.append('Imported datums: ' + ', '.join(f'{d["name"]} ({d["kind"]})' for d in datums))
    for d in part.get('datumsSkipped') or []:
        lines.append(f'Datum not offered: {d.get("name")}: {d.get("reason")}')
    return lines


_summaryLines_W3B.__wrapped__ = _summaryLines_noW3B
summaryLines = _summaryLines_W3B


# ------------------------------------------------- HO3 wave 4 lane W4B (library materials; module tail)
# A region material the import added from FoamFlow's own material library (base/boundary/handoff_regions.py
# W4B block) is listed as "added from the library" with the entry it came from (``addedFromLibrary``); a
# material selected from the project's own materials keeps its entry as before.
_buildSummary_noW4B = buildSummary


def _buildSummary_W4B(manifest: dict, provenance: Optional[dict] = None, *, sourceName: str = '',
                      record=None, notes: Iterable[str] = (), importedAt: Optional[str] = None) -> dict:
    summary = _buildSummary_noW4B(manifest, provenance, sourceName=sourceName, record=record, notes=notes,
                                  importedAt=importedAt)
    part = summary.get('w3b')
    if not part or record is None:
        return summary
    try:
        from foamflow.base.boundary import handoff_regions
        for m in part.get('materials') or []:
            label = handoff_regions.libraryOfRegion(record, m.get('region', ''))
            if m.get('selected') and label:
                m['addedFromLibrary'] = label
    except Exception:  # noqa: BLE001 - the rest of the summary stands
        logger.warning('library part of the import summary not built', exc_info=True)
    return summary


_buildSummary_W4B.__wrapped__ = _buildSummary_noW4B
buildSummary = _buildSummary_W4B

_summaryLines_noW4B = summaryLines


def _summaryLines_W4B(summary: dict) -> list:
    lines = _summaryLines_noW4B(summary)
    for m in ((summary or {}).get('w3b') or {}).get('materials') or []:
        if not m.get('addedFromLibrary'):
            continue
        where = m.get('region') or 'region0'
        old = f'Material of {where}: "{m.get("carried")}" selected from FoamFlow\'s materials'
        new = f'Material of {where}: "{m.get("carried")}" added from the library ({m["addedFromLibrary"]})'
        lines = [new if line == old else line for line in lines]
    return lines


_summaryLines_W4B.__wrapped__ = _summaryLines_noW4B
summaryLines = _summaryLines_W4B
# ------------------------------------------------- HO3 wave 4 lane W4A (rotor interface and walls; module tail)
# The summary's W4A part (key ``w4a``, base/boundary/handoff_rotor.py summaryOf): each rotating part's
# interface (coupled non-conformally for MRF and sliding mesh alike) and its walls (they follow the choice;
# nothing is switched on by the import). Appended so no cited line moves.
_buildSummary_noW4A = buildSummary
_summaryLines_noW4A = summaryLines


def _buildSummary_W4A(manifest: dict, provenance: Optional[dict] = None, **kwargs) -> dict:
    summary = _buildSummary_noW4A(manifest, provenance, **kwargs)
    try:
        from foamflow.base.boundary import handoff_rotor
        part = handoff_rotor.summaryOf(manifest or {})
    except Exception:  # noqa: BLE001 - the rest of the summary stands
        logger.warning('W4A part of the import summary not built', exc_info=True)
        part = None
    if part:
        summary['w4a'] = part
    return summary


def _summaryLines_W4A(summary: dict) -> list:
    from foamflow.base.boundary import handoff_rotor
    return _summaryLines_noW4A(summary) + handoff_rotor.summaryLines((summary or {}).get('w4a'))


_buildSummary_W4A.__wrapped__ = _buildSummary_noW4A
_summaryLines_W4A.__wrapped__ = _summaryLines_noW4A
buildSummary = _buildSummary_W4A
summaryLines = _summaryLines_W4A

#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Carry the dictionaries a source case's own mesh scripts need (FF-0208).

A case imported from an existing OpenFOAM case (tutorial or user case) usually
meshes through its own ``Allmesh`` / ``Allrun.pre`` / ``Allrun``. Those scripts
run utilities (createZones, topoSet, ...) that read ``system/<utility>Dict``
files FoamFlow neither models nor generates. Importing only ``constant/`` lost
them, so the exported case could not be re-meshed.

``preserveScriptDictionaries`` parses the scripts, maps each utility (and each
``-dict`` argument) to the system file it reads, and copies the file from the
source case. It never overwrites a file that already exists in the target and
never carries a dictionary FoamFlow generates itself. The scripts are copied
too (again without overwriting), and a small manifest records what came over.
"""

import json
import logging
import re
import shlex
import shutil
from pathlib import Path, PurePosixPath

logger = logging.getLogger(__name__)

SCRIPT_NAMES = ('Allmesh', 'Allrun.pre', 'Allrun')
MANIFEST_NAME = 'foamflow_preserved_files.json'

# Utility -> default dictionary under system/.
UTILITY_DICTIONARIES = {
    'blockMesh': 'blockMeshDict',
    'createZones': 'createZonesDict',
    'topoSet': 'topoSetDict',
    'refineMesh': 'refineMeshDict',
    'mirrorMesh': 'mirrorMeshDict',
    'extrudeMesh': 'extrudeMeshDict',
    'createBaffles': 'createBafflesDict',
    'createPatch': 'createPatchDict',
    'snappyHexMesh': 'snappyHexMeshDict',
    'foamyHexMesh': 'foamyHexMeshDict',
    'surfaceFeatures': 'surfaceFeaturesDict',
    'surfaceFeatureExtract': 'surfaceFeatureExtractDict',
    'subsetMesh': 'subsetMeshDict',
    'changeDictionary': 'changeDictionaryDict',
    'mapFields': 'mapFieldsDict',
    'collapseEdges': 'collapseDict',
    'extrudeToRegionMesh': 'extrudeToRegionMeshDict',
    'splitMesh': 'splitMeshDict',
}

# Dictionaries FoamFlow writes itself on every case generation: the source copy
# must never stand in for them.
GENERATED_DICTIONARIES = frozenset({
    'controlDict', 'fvSchemes', 'fvSolution', 'decomposeParDict',
    'fvModels', 'fvConstraints', 'setFieldsDict', 'regionSolvers',
})

_RUNNERS = {'runApplication', 'runParallel'}


def _commandLines(text: str):
    """Logical script lines: backslash continuations joined, comments dropped."""
    joined = re.sub(r'\\\r?\n', ' ', text)
    for line in joined.splitlines():
        line = line.split('#', 1)[0].strip()
        if line:
            yield line


def referencedDictionaries(scriptText: str) -> list:
    """Case-relative files the script's utilities read, in script order."""
    found = []

    def add(name):
        if name and name not in found:
            found.append(name)

    for line in _commandLines(scriptText):
        try:
            tokens = shlex.split(line, posix=True)
        except ValueError:
            tokens = line.split()
        if not tokens:
            continue
        # "runApplication [-o|-a] util args" / "runParallel [-s x] util args" / bare "util args".
        idx = 0
        if tokens[0] in _RUNNERS:
            idx = 1
            while idx < len(tokens) and tokens[idx].startswith('-'):
                idx += 2 if tokens[idx] == '-s' else 1
        if idx >= len(tokens):
            continue
        utility = tokens[idx]
        args = tokens[idx + 1:]
        explicit = None
        for i, a in enumerate(args):
            if a == '-dict' and i + 1 < len(args):
                explicit = args[i + 1]
        if explicit:
            add(explicit)
        elif utility in UTILITY_DICTIONARIES:
            add('system/' + UTILITY_DICTIONARIES[utility])
    return [n if '/' in n else 'system/' + n for n in found]


def _safeRelative(rel: str):
    """Case-relative path of an in-case file reference, or None when it escapes."""
    p = PurePosixPath(rel.replace('\\', '/'))
    if p.is_absolute() or '..' in p.parts or any('$' in part for part in p.parts):
        return None
    return p


def preserveScriptDictionaries(sourceCase, targetCase) -> dict:
    """Copy the mesh scripts of ``sourceCase`` and the dictionaries they need.

    Returns ``{'scripts': [...], 'dictionaries': [...], 'skipped': {rel: reason}}``
    (case-relative posix names). Never raises for a missing or unreadable file.
    """
    result = {'scripts': [], 'dictionaries': [], 'skipped': {}}
    sourceCase, targetCase = Path(sourceCase), Path(targetCase)
    try:
        if not sourceCase.is_dir():
            return result
        references = []
        for name in SCRIPT_NAMES:
            script = sourceCase / name
            if not script.is_file():
                continue
            try:
                text = script.read_text(encoding='utf-8', errors='replace')
            except OSError:
                logger.warning('Cannot read %s', script, exc_info=True)
                continue
            for ref in referencedDictionaries(text):
                if ref not in references:
                    references.append(ref)
            dest = targetCase / name
            if not dest.exists():
                shutil.copyfile(script, dest)
                result['scripts'].append(name)

        for ref in references:
            rel = _safeRelative(ref)
            if rel is None:
                result['skipped'][ref] = 'outside the case'
            elif rel.name in GENERATED_DICTIONARIES:
                result['skipped'][rel.as_posix()] = 'generated by FoamFlow'
            elif not (sourceCase / rel).is_file():
                result['skipped'][rel.as_posix()] = 'not in the source case'
            elif (targetCase / rel).exists():
                result['skipped'][rel.as_posix()] = 'already in the case'
            else:
                (targetCase / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(sourceCase / rel, targetCase / rel)
                result['dictionaries'].append(rel.as_posix())

        if result['scripts'] or result['dictionaries']:
            logger.info('Preserved from %s: scripts %s, dictionaries %s', sourceCase,
                        result['scripts'], result['dictionaries'])
            (targetCase / MANIFEST_NAME).write_text(
                json.dumps({'source': str(sourceCase), **result}, indent=2), encoding='utf-8')
    except Exception:
        logger.warning('Mesh-script dictionaries not preserved.', exc_info=True)
    return result


def carryPreservedFiles(sourceCase, targetCase) -> list:
    """Copy the files the manifest of ``sourceCase`` lists into ``targetCase``.

    Used by Save As, which builds a fresh case from the mesh only. Existing
    target files stay as they are. Returns the case-relative names copied.
    """
    sourceCase, targetCase = Path(sourceCase), Path(targetCase)
    copied = []
    try:
        manifest = sourceCase / MANIFEST_NAME
        if not manifest.is_file():
            return copied
        record = json.loads(manifest.read_text(encoding='utf-8'))
        for name in [*record.get('scripts', []), *record.get('dictionaries', [])]:
            rel = _safeRelative(name)
            if rel is None or not (sourceCase / rel).is_file() or (targetCase / rel).exists():
                continue
            (targetCase / rel).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(sourceCase / rel, targetCase / rel)
            copied.append(rel.as_posix())
        if not (targetCase / MANIFEST_NAME).exists():
            shutil.copyfile(manifest, targetCase / MANIFEST_NAME)
    except Exception:
        logger.warning('Preserved mesh-script files not carried.', exc_info=True)
    return copied


def skippedMessage(result: dict) -> str:
    """Text naming the script references that were not carried; '' when none was lost.

    Files FoamFlow generates itself or that already exist are not losses.
    """
    lost = {k: v for k, v in (result or {}).get('skipped', {}).items()
            if v in ('outside the case', 'not in the source case')}
    if not lost:
        return ''
    return ('These files, read by the mesh scripts of the imported case, were not carried into the case: '
            + '; '.join(f'{k} ({v})' for k, v in lost.items()) + '.')


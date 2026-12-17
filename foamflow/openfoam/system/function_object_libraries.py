# -*- coding: utf-8 -*-
"""FF-0105. Which library a function-object type needs before v13 can build it.

`foamRun` does not link `libfieldFunctionObjects.so` or
`libutilityFunctionObjects.so`. Every type registered in them carries
`requiresExplicitLibs: true` and `linkedByDefaultIn: []` in the v13 registry
snapshot, so a `controlDict` that names `volFieldValue` without loading the
library aborts on the first timestep with an unknown-type error -- which is
what a Surface or Volume monitor authored in the GUI used to produce.

The two sets below are the type names those libraries register, taken from
`tools/exhaustive_validation/contracts/openfoam_foundation_v13/
registry_snapshot.json`. They are literals here rather than a read of that file
because the product must not depend on a validation contract at runtime;
`tests/test_the_monitor_the_gui_offers_aborts_the_solver.py` re-derives both
sets from the snapshot and fails if these drift from it.

The library goes in the CASE-LEVEL `libs` list, the way `atmosphericModels` already
does (the cloud libraries are the exception, see D-LIBCLOUD below), not in a per-function-object `libs` entry:
`V13ControlDictWriter.adjust_function_object` deletes `libs` for every type
outside ('coded', 'age', 'scalarTransport'), and one case-level entry covers
every function object in the case.
"""
from __future__ import annotations

# `lib` and `.so` are added by `ControlDictWriter.adjust_libs`.
FIELD_FUNCTION_OBJECTS_LIB = 'fieldFunctionObjects'
UTILITY_FUNCTION_OBJECTS_LIB = 'utilityFunctionObjects'

FIELD_FUNCTION_OBJECT_TYPES = frozenset({
    'CourantNo', 'Lambda2', 'MachNo', 'PecletNo', 'Q', 'XiReactionRate',
    'add', 'age', 'bXiProgress', 'blendingFactor', 'comfort',
    'components', 'cutLayerAverage', 'cylindrical', 'ddt', 'div',
    'divide', 'enstrophy', 'fieldAverage',
    'fieldCoordinateSystemTransform', 'fieldValueDelta', 'flowType',
    'grad', 'histogram', 'interfaceHeight', 'layerAverage', 'log',
    'mag', 'magSqr', 'multiply', 'nearWallFields',
    'patchCutLayerAverage', 'power', 'pressure', 'processorField',
    'randomise', 'readFields', 'reconstruct', 'regionSizeDistribution',
    'scale', 'shearStress', 'specieAdvectiveFlux',
    'specieDiffusiveFlux', 'specieFlux', 'streamFunction',
    'streamlines', 'subtract', 'surfaceFieldValue',
    'surfaceInterpolate', 'totalEnthalpy', 'tr', 'turbulenceFields',
    'turbulenceIntensity', 'uniform', 'volField', 'volFieldValue',
    'vorticity', 'wallHeatFlux', 'wallHeatTransferCoeff',
    'wallShearStress', 'writeCellCentres', 'writeCellVolumes', 'yPlus',
})

UTILITY_FUNCTION_OBJECT_TYPES = frozenset({
    'checkMesh', 'coded', 'removeObjects', 'residuals', 'setTimeStep',
    'setWriteInterval', 'stopAtClockTime', 'stopAtFile',
    'stopAtTimeStep', 'systemCall', 'time', 'timeActivatedFileUpdate',
    'timeStep', 'userTimeStep', 'writeDictionary', 'writeObjects',
})


def librariesForFunctionObjects(types) -> list:
    """Case-level library names the given function-object types require.

    `types` is whatever the finished `controlDict` actually names, so a type
    the product stops emitting stops pulling its library in, and a type it
    starts emitting brings one without anyone having to remember.

    The utility library is gated on `requires_utilityFunctionObjectsLib`,
    which is what that capability flag has always meant and, until this
    function existed, nothing in production read.
    """
    from foamflow.openfoam.backend_capabilities import get_capabilities

    names = {t for t in types if t}
    libs = []
    if names & FIELD_FUNCTION_OBJECT_TYPES:
        libs.append(FIELD_FUNCTION_OBJECTS_LIB)
    if (names & UTILITY_FUNCTION_OBJECT_TYPES
            and get_capabilities().requires_utilityFunctionObjectsLib):
        libs.append(UTILITY_FUNCTION_OBJECTS_LIB)
    return libs


# D-LIBCLOUD (r1119-b). The two libraries that hold or link the v13 Lagrangian
# cloud (src/Lagrangian/cloud, and cloudFunctionObjects whose Make/options
# links -lLagrangianCloud) must NOT be in the case-level `libs`: decomposePar
# loads case-level libraries, and with libLagrangianCloud loaded the `carrier`
# source of 0/Lagrangian/<cloud>/U looks the cloud up and aborts ("is not a
# cloud, it is a objectRegistry"), so no one-way cloud case could run in
# parallel. The v13 TJunction tutorial loads it inside the cloud function
# object (system/functions: cloud { libs ("libLagrangianCloud.so"); }), which
# only the solver constructs. These go per function object instead.
CLOUD_LIBRARY = 'LagrangianCloud'
CLOUD_FUNCTION_OBJECTS_LIBRARY = 'LagrangianCloudFunctionObjects'
_CLOUD_LIBRARY_FILES = frozenset({f'lib{CLOUD_LIBRARY}.so', f'lib{CLOUD_FUNCTION_OBJECTS_LIBRARY}.so'})


def cloudLibraryFor(fo_type):
    """The cloud-dependent library a function-object type needs, or None."""
    from foamflow.openfoam.lagrangian.v13_writers import CLOUD_TYPES
    from foamflow.openfoam.function_objects.custom import V13_FUNCTION_OBJECT_LIBRARIES
    if fo_type in CLOUD_TYPES:
        return CLOUD_LIBRARY
    if V13_FUNCTION_OBJECT_LIBRARIES.get(fo_type) == CLOUD_FUNCTION_OBJECTS_LIBRARY:
        return CLOUD_FUNCTION_OBJECTS_LIBRARY
    return None


def moveCloudLibrariesIntoFunctionObjects(data: dict, adjust_libs) -> dict:
    """Take the cloud libraries out of controlDict's case-level `libs` and put
    each into the `libs` of the function objects whose type needs it."""
    for fo in (data.get('functions') or {}).values():
        if isinstance(fo, dict) and (lib := cloudLibraryFor(fo.get('type'))):
            entries = list(fo.get('libs') or [])
            entry = adjust_libs([lib])[0]
            if entry not in entries:
                fo['libs'] = entries + [entry]
    if 'libs' in data:
        kept = [lib for lib in data['libs'] if str(lib).strip().strip('"') not in _CLOUD_LIBRARY_FILES]
        if kept:
            data['libs'] = kept
        else:
            del data['libs']
    return data


# D-LIBCLOUD on disk (R11.20 F2, 2026-12-18). moveCloudLibrariesIntoFunctionObjects fixes every controlDict FoamFlow
# BUILDS; a case written before that fix (or edited by hand) can still hold "libLagrangianCloud.so" in its case-level
# `libs`. The Cores Apply / parallel preparation runs decomposePar on the controlDict on disk, which then loads the
# cloud library and aborts on the `carrier` source of 0/Lagrangian/<cloud>/U ("lookup of cloud ... is not a cloud,
# it is a objectRegistry"). Re-verified 2026-12-18 in WSL OpenFOAM 13: TJunction and stackPlume decompose rc 0 as the
# v13 tutorials write them, rc 134 with the library added to case-level libs; TJunction then runs on 4 ranks.
# This is a text edit (FoamFlow's own writer layout, coded #{ #} blocks left untouched): the cloud libraries leave
# the case-level list and go into the `libs` of each function object whose type needs them.
def _skipString(text, i):
    j = i + 1
    while j < len(text) and text[j] != '"':
        j += 2 if text[j] == '\\' else 1
    return j + 1


def _blockEnd(text, open_brace):
    """Index just past the brace that closes the one at `open_brace` (strings, comments, #{ #} skipped)."""
    depth, i, n = 0, open_brace, len(text)
    while i < n:
        c = text[i]
        if c == '"':
            i = _skipString(text, i)
            continue
        if text.startswith('#{', i):
            k = text.find('#}', i + 2)
            i = n if k < 0 else k + 2
            continue
        if text.startswith('//', i):
            k = text.find('\n', i)
            i = n if k < 0 else k
            continue
        if text.startswith('/*', i):
            k = text.find('*/', i + 2)
            i = n if k < 0 else k + 2
            continue
        if c == '{':
            depth += 1
        elif c == '}':
            depth -= 1
            if depth == 0:
                return i + 1
        i += 1
    return -1


def _topLevelEntries(text, start, end):
    """(name, key_start, open_brace, close_end) of every `name { ... }` entry directly inside text[start:end]."""
    import re
    out, i = [], start
    pat = re.compile(r'\s*([A-Za-z_][\w:.\-]*)\s*\{')
    while i < end:
        m = pat.match(text, i)
        if m and m.end() <= end:
            ob = m.end() - 1
            ce = _blockEnd(text, ob)
            if ce < 0:
                break
            out.append((m.group(1), m.start(1), ob, ce))
            i = ce
            continue
        # not a sub-dict: skip one statement / line
        k = text.find('\n', i)
        i = end if k < 0 or k >= end else k + 1
    return out


def stripCaseLevelCloudLibraries(text: str):
    """Return (new_text, changed). Cloud libraries leave controlDict's case-level `libs` and go into the `libs` of
    the function objects that need them (the v13 TJunction layout)."""
    import re
    m = re.search(r'(?m)^libs\s*\((.*?)\)\s*;[ \t]*\r?\n?', text, re.S)
    if not m:
        return text, False
    entries = re.findall(r'"([^"]*)"|(\S+)', m.group(1))
    names = [a or b for a, b in entries]
    if not any(n in _CLOUD_LIBRARY_FILES for n in names):
        return text, False
    nl = '\r\n' if '\r\n' in text else '\n'
    kept = [n for n in names if n not in _CLOUD_LIBRARY_FILES]
    repl = ('libs' + nl + '  (' + nl + ''.join(f'    "{n}"{nl}' for n in kept) + '  );' + nl) if kept else ''
    text = text[:m.start()] + repl + text[m.end():]
    fm = re.search(r'(?m)^functions\s*\{', text)
    if fm:
        ob = fm.end() - 1
        ce = _blockEnd(text, ob)
        inserts = []
        for _name, _ks, fo_ob, fo_ce in _topLevelEntries(text, ob + 1, ce - 1):
            body = text[fo_ob:fo_ce]
            tm = re.search(r'(?m)^\s*type\s+([A-Za-z_]\w*)\s*;[^\n]*\n', body)
            lib = cloudLibraryFor(tm.group(1)) if tm else None
            if not lib or f'lib{lib}.so' in body:
                continue
            line_start = body.rfind('\n', 0, tm.start(1)) + 1
            indent = re.match(r'[ \t]*', body[line_start:]).group(0)
            inserts.append((fo_ob + tm.end(), f'{indent}libs ("lib{lib}.so");{nl}'))
        for pos, s in sorted(inserts, reverse=True):
            text = text[:pos] + s + text[pos:]
    return text, True


def fixCaseLevelCloudLibrariesOnDisk(case_root) -> bool:
    """Apply stripCaseLevelCloudLibraries to <case>/system/controlDict; True when the file changed."""
    from pathlib import Path
    path = Path(case_root) / 'system' / 'controlDict'
    try:
        raw = path.read_bytes()
    except OSError:
        return False
    try:
        text = raw.decode('utf-8')
    except UnicodeDecodeError:
        return False
    new, changed = stripCaseLevelCloudLibraries(text)
    if changed and new != text:
        path.write_bytes(new.encode('utf-8'))
        return True
    return False

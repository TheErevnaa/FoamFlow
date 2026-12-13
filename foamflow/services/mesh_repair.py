#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Mesh repair backend (WP-35b, decision D-6: it runs, with a backup).

OpenFOAM v13 has no single repair command, only separate utilities that each fix one kind
of problem.  This module holds the utility catalogue (ported from the mockup's ``MR``),
builds the exact argv, backs ``constant/polyMesh`` up to ``constant/polyMesh.orig`` BEFORE
anything runs, runs the utility, re-runs checkMesh and returns a before / after table.

Safety rules (all tested without OpenFOAM, with a fake runner):
- the backup is taken before the utility starts and the run is refused if it fails;
- the run is refused when free disk space is below about 2x the polyMesh size;
- an existing ``polyMesh.orig`` is never overwritten silently (policy: refuse / replace / numbered);
- a failed utility leaves ``constant/polyMesh`` byte-identical (it is restored from the backup);
- ``restoreBackup`` puts the original bytes back.

The runner is injectable: ``runner(argv, cwd, onOutput) -> returncode`` (sync or async).  The
default runner reuses ``foamflow_core.run.RunParallelUtility`` (the Solver Environment).
"""

import hashlib
import inspect
import re
import shutil
from dataclasses import dataclass, field
from pathlib import Path

POLY_MESH = 'polyMesh'
BACKUP_NAME = 'polyMesh.orig'
SPACE_FACTOR = 2

EXISTING_REFUSE = 'refuse'      # default: never overwrite a backup silently
EXISTING_REPLACE = 'replace'    # explicit user choice: discard the old backup
EXISTING_NUMBERED = 'numbered'  # explicit user choice: keep it, write polyMesh.orig.1, .2, ...

CHECK_MESH_ARGS = ('checkMesh', '-allGeometry', '-allTopology')


@dataclass(frozen=True)
class RepairUtility:
    key: str
    program: str
    title: str
    when: str
    options: tuple   # option hints as in the mockup: '-flag', 'label [unit]' or 'label: fixed text'
    suggestedFor: tuple = ()


UTILITIES = (
    RepairUtility('collapse', 'collapseEdges', 'Collapse tiny edges and sliver faces',
                  'High skewness, tiny edges, near-zero face areas',
                  ('-collapseFaces', 'collapseDict: minimumEdgeLength, maximumMergeAngle'),
                  ('skewness', 'faceAreas')),
    RepairUtility('combine', 'combinePatchFaces', 'Merge coplanar boundary faces',
                  'Thousands of small faces on a flat patch (STL import)',
                  ('featureAngle [°]', '-concaveAngle', '-meshQuality')),
    RepairUtility('zip', 'zipUpMesh', 'Close open cells',
                  '"open cells" / unzipped edges reported by topology checks', ()),
    RepairUtility('baffles', 'mergeBaffles', 'Merge duplicate (baffle) faces',
                  'Duplicate internal faces after import or createBaffles', ('-fields',)),
    RepairUtility('stitch', 'stitchMesh', 'Stitch two patches into one',
                  'Matching but disconnected patches after mergeMeshes',
                  ('patchPairs: "((patch1 patch2) ...)"', '-tol', '-fields')),  # FA-RP4-4: stitchMesh.C:32-36,80-95,109
    RepairUtility('ncc', 'createNonConformalCouples', 'Couple non-matching patches',
                  'Patches that touch but whose faces do not match', ('patch pairs',)),
    RepairUtility('flatten', 'flattenMesh', 'Flatten a 2D mesh',
                  '"2D mesh not planar": empty patches slightly warped', (), ('planar',)),
    RepairUtility('autopatch', 'autoPatch', 'Split patches by feature angle',
                  'One patch that should be several walls', ('featureAngle [°]',)),
    RepairUtility('subset', 'subsetMesh', 'Remove bad cells',
                  'Keeps only the cells of a cellSet or cellZone (it removes the others)',
                  ('-cellSet <name> or -cellZone <name>', '-patch <name> for exposed faces')),
    RepairUtility('renumber', 'renumberMesh', 'Renumber for speed',
                  'Not a quality fix: lowers bandwidth so solvers run faster', ('-noFields',)),
    RepairUtility('reorder', 'reorderPatches', 'Reorder patches',
                  'Patch order differs between regions or decomposed cases', ()),
)


def utility(key):
    for u in UTILITIES:
        if u.key == key or u.program == key:
            return u
    raise KeyError(key)


# FA-RW2-8: these open the default mesh only (createPolyMesh.H), no -region option.
NO_REGION_OPTION = frozenset({'combinePatchFaces', 'flattenMesh', 'autoPatch'})


class MeshRepairError(Exception):
    """A repair was refused or failed; the message is user-presentable."""


# --------------------------------------------------------------------------- argv / preview

def buildArgv(program, case, args=(), noOverwrite=False, region=''):
    """The exact argv that runs: ``<program> <args> [-noOverwrite] [-region <r>] -case <case>``."""
    argv = [program, *[str(a) for a in args if str(a)]]
    if noOverwrite:
        argv.append('-noOverwrite')
    if region:
        argv += ['-region', str(region)]
    argv += ['-case', str(case)]
    return argv


def checkArgv(case, region=''):
    return [*CHECK_MESH_ARGS, *(['-region', str(region)] if region else []), '-case', str(case)]


def _shell(argv):
    return ' '.join(a if re.fullmatch(r'[\w./:=+@%-]+', a) else '"%s"' % a for a in argv)


@dataclass
class RepairRequest:
    case: Path
    program: str
    args: tuple = ()
    noOverwrite: bool = False
    backup: bool = True
    recheck: bool = True
    existingBackup: str = EXISTING_REFUSE
    allowNoBackup: bool = False   # only meaningful when the mesh would be overwritten
    region: str = ''              # FA-RW2-8: constant/<region>/polyMesh of a multi-region case

    def argv(self):
        return buildArgv(self.program, self.case, self.args, self.noOverwrite, self.region)

    def needsBackup(self):
        return self.backup or (not self.noOverwrite and not self.allowNoBackup)

    def preview(self):
        """The text of the command box: exactly what will run, in order."""
        lines = []
        if self.needsBackup():
            sub = self.region + '/' if self.region else ''
            lines.append('cp -r constant/%s%s constant/%s%s' % (sub, POLY_MESH, sub, BACKUP_NAME))
        lines.append(_shell(self.argv()))
        if self.recheck:
            lines.append(_shell(checkArgv(self.case, self.region)))
        return '\n'.join(lines)


# --------------------------------------------------------------------------- file helpers

def polyMeshDir(case, region=''):
    return Path(case) / 'constant' / (region or '') / POLY_MESH


def backupDir(case, region=''):
    return Path(case) / 'constant' / (region or '') / BACKUP_NAME


def treeSize(path):
    return sum(p.stat().st_size for p in Path(path).rglob('*') if p.is_file())


def treeHash(path):
    """sha256 over relative names and bytes of every file below ``path`` (order independent)."""
    root = Path(path)
    h = hashlib.sha256()
    if not root.is_dir():
        return h.hexdigest()
    for p in sorted(q for q in root.rglob('*') if q.is_file()):
        h.update(p.relative_to(root).as_posix().encode('utf-8') + b'\0')
        h.update(p.read_bytes())
        h.update(b'\0')
    return h.hexdigest()


def freeBytes(path):
    return shutil.disk_usage(path).free


def _copyTree(src, dst):
    shutil.copytree(src, dst)


def _rmTree(path):
    shutil.rmtree(path)


def _numberedName(case, region=''):
    n = 1
    while (backupDir(case, region).parent / ('%s.%d' % (BACKUP_NAME, n))).exists():
        n += 1
    return backupDir(case, region).parent / ('%s.%d' % (BACKUP_NAME, n))


def makeBackup(case, existing=EXISTING_REFUSE, region=''):
    """Copy constant/polyMesh to constant/polyMesh.orig; raise MeshRepairError and change
    nothing that existed before when it cannot be done.  Returns the backup path."""
    mesh = polyMeshDir(case, region)
    if not mesh.is_dir():
        raise MeshRepairError('There is no constant/polyMesh in this case to repair.')
    target = backupDir(case, region)
    if target.exists():
        if existing == EXISTING_NUMBERED:
            target = _numberedName(case, region)
        elif existing != EXISTING_REPLACE:
            raise MeshRepairError(
                '%s already exists. It was not overwritten. Restore it, rename it, or choose '
                '"replace the old backup" / "keep both" and run again.' % BACKUP_NAME)
    need = SPACE_FACTOR * treeSize(mesh)
    free = freeBytes(mesh.parent)
    if free < need:
        raise MeshRepairError('Not enough free disk space for the backup: %d bytes free, about %d needed.'
                              % (free, need))
    tmp = target.parent / (target.name + '.partial')
    try:
        if tmp.exists():
            _rmTree(tmp)
        _copyTree(mesh, tmp)
        if treeHash(tmp) != treeHash(mesh):
            raise OSError('backup copy differs from the mesh')
        if target.exists():          # only reachable with EXISTING_REPLACE
            _rmTree(target)
        tmp.rename(target)
    except Exception as e:           # noqa: BLE001 - any copy failure refuses the run
        try:
            if tmp.exists():
                _rmTree(tmp)
        except OSError:
            pass
        raise MeshRepairError('The backup of constant/polyMesh failed (%s). Nothing was run.' % e) from e
    return target


def restoreBackup(case, backup=None, region=''):
    """Put the original bytes of the backup back as constant/polyMesh.  The backup is kept."""
    backup = Path(backup) if backup else backupDir(case, region)
    if not backup.is_dir():
        raise MeshRepairError('There is no %s to restore.' % backup.name)
    mesh = polyMeshDir(case, region)
    tmp = mesh.parent / (POLY_MESH + '.restoring')
    if tmp.exists():
        _rmTree(tmp)
    _copyTree(backup, tmp)
    if treeHash(tmp) != treeHash(backup):
        _rmTree(tmp)
        raise MeshRepairError('Restore failed: the copy differs from the backup. polyMesh was not touched.')
    if mesh.exists():
        _rmTree(mesh)
    tmp.rename(mesh)
    return mesh


# --------------------------------------------------------------------------- checkMesh parse

_NUM = r'[-+]?\d*\.?\d+(?:[eE][-+]?\d+)?'
_PATTERNS = (
    ('cells', re.compile(r'^\s*cells:\s+(\d+)', re.M)),
    ('faces', re.compile(r'^\s*faces:\s+(\d+)', re.M)),
    ('points', re.compile(r'^\s*points:\s+(\d+)', re.M)),
    ('nonOrtho', re.compile(r'Mesh non-orthogonality Max:\s*(%s)' % _NUM)),
    ('skewness', re.compile(r'Max skewness\s*=\s*(%s)' % _NUM)),
    # FA-RL6-3: the failing print forms (primitiveMeshCheck.C:724, :850-851) too
    ('aspect', re.compile(r'Max aspect ratio(?:\s*=|:)\s*(%s)' % _NUM)),
    ('minVol', re.compile(r'(?:Min volume\s*=|Minimum negative volume:)\s*(%s)' % _NUM)),
)


def parseCheckMesh(text):
    """Pull the headline numbers and the verdict out of checkMesh output."""
    out = {}; blocks = _time_blocks(text); text = blocks[-1]  # noqa: E702 FA-A14-5: the last time is the result
    for key, rx in _PATTERNS:
        m = rx.search(text) or _search_earlier(rx, blocks)
        if m:
            out[key] = float(m.group(1)) if key not in ('cells', 'faces', 'points') else int(m.group(1))
    m = re.search(r'Failed\s+(\d+)\s+mesh checks', text)
    if m:
        out['failed'] = int(m.group(1))
    elif re.search(r'Mesh OK', text):
        out['failed'] = 0
    return out


_ROWS = (('cells', 'Cells'), ('faces', 'Faces'), ('points', 'Points'),
         ('nonOrtho', 'Max non-orthogonality'), ('skewness', 'Max skewness'),
         ('aspect', 'Max aspect ratio'), ('minVol', 'Min cell volume'), ('failed', 'Failed checks'))


def beforeAfterRows(before, after):
    """[(label, before, after)] for every quantity either side reported; missing shows '-'."""
    def fmt(v):
        if v is None:
            return '-'
        return str(v) if isinstance(v, int) else '%.6g' % v
    return [(label, fmt(before.get(k)), fmt(after.get(k)))
            for k, label in _ROWS if k in before or k in after]


# --------------------------------------------------------------------------- runner + service

async def defaultRunner(argv, cwd, onOutput):
    """Run argv in the Solver Environment (the same process layer checkMesh uses)."""
    from foamflow_core.run import RunParallelUtility
    proc = RunParallelUtility(argv[0], *argv[1:], cwd=cwd, parallel=None)
    proc.output.connect(onOutput)
    proc.errorOutput.connect(onOutput)
    await proc.start()
    return await proc.wait()


@dataclass
class RepairResult:
    ok: bool = False
    status: str = ''           # 'ok' | 'refused' | 'failed'
    message: str = ''
    returncode: int = None
    argv: list = field(default_factory=list)
    backupPath: Path = None
    restored: bool = False     # the mesh was put back automatically after a failure
    before: dict = field(default_factory=dict)
    after: dict = field(default_factory=dict)
    rows: list = field(default_factory=list)
    log: str = ''


async def _call(runner, argv, cwd, onOutput):
    r = runner(argv, cwd, onOutput)
    if inspect.isawaitable(r):
        r = await r
    return r


async def runRepair(request, runner=None, console=None):
    """Back up, run the utility, re-check.  Never raises for an expected refusal or failure:
    the outcome is in the RepairResult.  ``console`` receives every output line (I-06
    ``appendConsole``)."""
    runner = runner or defaultRunner
    case = Path(request.case)
    res = RepairResult(argv=request.argv())
    lines = []

    def emit(text):
        lines.append(text)
        if console is not None:
            console(text)

    mesh = polyMeshDir(case, request.region)
    try:
        if request.needsBackup():
            res.backupPath = makeBackup(case, request.existingBackup, request.region)
            emit('Backup: constant/%s -> constant/%s' % (POLY_MESH, res.backupPath.name))
        elif not mesh.is_dir():
            raise MeshRepairError('There is no constant/polyMesh in this case to repair.')
    except MeshRepairError as e:
        res.status, res.message = 'refused', str(e)
        emit(res.message)
        res.log = '\n'.join(lines)
        return res

    original = treeHash(mesh)
    if request.recheck:
        buf = []
        emit('$ ' + _shell(checkArgv(case, request.region)))
        try:
            await _call(runner, checkArgv(case, request.region), case, lambda t: (buf.append(t), emit(t)))
        except Exception as e:   # noqa: BLE001 - the before-check is informational
            emit('checkMesh (before) could not run: %s' % e)
        res.before = parseCheckMesh('\n'.join(buf))

    writeRequiredDicts(case, request.program, request.args, emit)  # FA-RW2-7
    emit('$ ' + _shell(res.argv))
    try:
        rc = await _call(runner, res.argv, case, emit)
        res.returncode = rc
        failure = None if rc in (0, None) else 'exited with code %s' % rc
    except Exception as e:       # noqa: BLE001 - cancelled / crashed utility
        failure = 'did not finish (%s)' % (e or type(e).__name__)

    if failure:
        res.status = 'failed'
        res.message = '%s %s.' % (request.program, failure)
        if res.backupPath is not None and treeHash(mesh) != original:
            restoreBackup(case, res.backupPath, request.region)
            res.restored = True
            res.message += ' constant/polyMesh was restored from the backup.'
        emit(res.message)
        res.log = '\n'.join(lines)
        return res

    if request.recheck:
        buf = []
        emit('$ ' + _shell(checkArgv(case, request.region)))
        try:
            await _call(runner, checkArgv(case, request.region), case, lambda t: (buf.append(t), emit(t)))
        except Exception as e:   # noqa: BLE001
            emit('checkMesh (after) could not run: %s' % e)
        res.after = parseCheckMesh('\n'.join(buf))
        res.rows = beforeAfterRows(res.before, res.after)

    res.ok, res.status = True, 'ok'
    res.message = '%s finished.' % request.program
    failed = res.after.get('failed') if request.recheck else None
    if failed:   # T3-36: the summary says what the table shows
        res.message += ' The mesh still fails %d mesh check%s.' % (failed, '' if failed == 1 else 's')
    res.log = '\n'.join(lines)
    return res


# FA-RW2-7: collapseEdges reads system/collapseDict (OpenFOAM 13 collapseEdges.C:96) and
# combinePatchFaces -meshQuality reads system/meshQualityDict (combinePatchFaces.C:330-346),
# both MUST_READ.  A missing one is written from the OpenFOAM 13 etc/caseDicts templates.
_FOAM_HEADER = (
    'FoamFile\n{\n    format      ascii;\n    class       dictionary;\n'
    '    object      %s;\n}\n\n')

_COLLAPSE_DICT_BODY = (
    'controlMeshQuality      on;\n\n'
    'controlMeshQualityCoeffs\n{\n'
    '    #includeEtc                 "caseDicts/mesh/generation/meshQualityDict"\n'
    '    edgeReductionFactor         0.5;\n'
    '    faceReductionFactor         0.5;\n'
    '    maximumSmoothingIterations  2;\n'
    '    maximumIterations           10;\n'
    '    maxPointErrorCount          5;\n}\n\n'
    'collapseEdgesCoeffs\n{\n'
    '    minimumEdgeLength   1e-6;\n'
    '    maximumMergeAngle   30;\n}\n\n'
    'collapseFacesCoeffs\n{\n'
    '    initialFaceLengthFactor     0.5;\n'
    '    maxCollapseFaceToPointSideLengthCoeff   0.3;\n'
    '    allowEarlyCollapseToPoint   on;\n'
    '    allowEarlyCollapseCoeff     0.2;\n'
    '    guardFraction               0.1;\n}\n')

_MESH_QUALITY_DICT_BODY = '#includeEtc "caseDicts/mesh/generation/meshQualityDict.cfg"\n'


def requiredDicts(program, args=()):
    """The system dictionaries ``program`` must read, as {name: text}."""
    args = [str(a) for a in args]
    if program == 'collapseEdges':
        return {'collapseDict': _FOAM_HEADER % 'collapseDict' + _COLLAPSE_DICT_BODY}
    if program == 'combinePatchFaces' and '-meshQuality' in args:
        return {'meshQualityDict': _FOAM_HEADER % 'meshQualityDict' + _MESH_QUALITY_DICT_BODY}
    return {}


def writeRequiredDicts(case, program, args=(), emit=None):
    """Write each dictionary ``program`` must read that the case lacks; never overwrite."""
    written = []
    for name, text in requiredDicts(program, args).items():
        path = Path(case) / 'system' / name
        if path.exists():
            continue
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        written.append(path)
        if emit is not None:
            emit('Wrote system/%s (OpenFOAM 13 defaults).' % name)
    return written

def _time_blocks(text):
    """FA-A14-5: checkMesh reports each time folder in its own "Time = " block (checkMesh.C:249-330); with
    -noOverwrite the repaired mesh is the last one.  Returns the blocks in order (the text itself if none)."""
    parts = re.split(r'(?m)^(?=Time = )', text or '')
    parts = [p for p in parts if p.strip()]
    return parts or [text or '']


def _search_earlier(rx, blocks):
    """A later block with geometry only (points moved) keeps the counts of the block before it."""
    for block in reversed(blocks[:-1]):
        m = rx.search(block)
        if m:
            return m
    return None

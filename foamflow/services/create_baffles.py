#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Run ``createBaffles`` from Mesh Interfaces (FA-RB2-8, user decision D10).

The region's baffle workflow (``RegionDB.getBaffleWorkflow``) is written to
``system[/<region>]/createBafflesDict`` by ``CreateBafflesDict``; this module then
- backs the region's polyMesh up the way Mesh Repair does (``mesh_repair``: a verified copy to
  ``polyMesh.orig`` next to it, never overwriting an older backup silently, refused on low disk);
- runs ``createBaffles -overwrite [-region <r>] -case <case>`` through an injectable runner
  (``runner(argv, cwd, onOutput) -> returncode``, sync or async; default ``mesh_repair.defaultRunner``).
  In OpenFOAM 13 overwriting is the default and ``-overwrite`` is the accepted deprecated spelling
  (src/OpenFOAM/include/addNoOverwriteOption.H, setNoOverwrite.H);
- puts the polyMesh back from the backup when the utility fails;
- registers each created patch in CoreDB, so the Boundary Conditions page and the 0/ writers know
  it. The physical type is the one the mesh loader proposes for that geometry
  (``polymesh_loader.defaultBoundaryType``); a patch CoreDB already has is left as it is.
"""

from dataclasses import dataclass, field
from pathlib import Path
from typing import List, Optional

from foamflow.services import mesh_repair as mr

PROGRAM = 'createBaffles'


def polyMeshDir(case, rname=''):
    return Path(case) / 'constant' / rname / mr.POLY_MESH if rname else mr.polyMeshDir(case)


def argv(case, rname=''):
    """``createBaffles -overwrite [-region <r>] -case <case>``."""
    args = ['-overwrite'] + (['-region', rname] if rname else [])
    return mr.buildArgv(PROGRAM, case, args)


def _numbered(target: Path) -> Path:
    n = 1
    while (target.parent / ('%s.%d' % (target.name, n))).exists():
        n += 1
    return target.parent / ('%s.%d' % (target.name, n))


def makeBackup(case, rname='', existing=mr.EXISTING_REFUSE) -> Path:
    """``mesh_repair.makeBackup`` for the region's polyMesh (``constant[/<r>]/polyMesh.orig``)."""
    if not rname:
        return mr.makeBackup(case, existing)
    mesh = polyMeshDir(case, rname)
    if not mesh.is_dir():
        raise mr.MeshRepairError('There is no constant/%s/polyMesh in this case.' % rname)
    target = mesh.parent / mr.BACKUP_NAME
    if target.exists():
        if existing == mr.EXISTING_NUMBERED:
            target = _numbered(target)
        elif existing != mr.EXISTING_REPLACE:
            raise mr.MeshRepairError(
                'constant/%s/%s already exists. It was not overwritten. Restore it, rename it, or choose '
                '"replace the old backup" / "keep both" and run again.' % (rname, mr.BACKUP_NAME))
    need = mr.SPACE_FACTOR * mr.treeSize(mesh)
    free = mr.freeBytes(mesh.parent)
    if free < need:
        raise mr.MeshRepairError('Not enough free disk space for the backup: %d bytes free, about %d needed.'
                                 % (free, need))
    tmp = target.parent / (target.name + '.partial')
    try:
        if tmp.exists():
            mr._rmTree(tmp)
        mr._copyTree(mesh, tmp)
        if mr.treeHash(tmp) != mr.treeHash(mesh):
            raise OSError('backup copy differs from the mesh')
        if target.exists():
            mr._rmTree(target)
        tmp.rename(target)
    except Exception as e:   # noqa: BLE001 - any copy failure refuses the run
        try:
            if tmp.exists():
                mr._rmTree(tmp)
        except OSError:
            pass
        raise mr.MeshRepairError('The backup of constant/%s/polyMesh failed (%s). Nothing was run.'
                                 % (rname, e)) from e
    return target


def restoreBackup(case, backup: Path, rname=''):
    if not rname:
        return mr.restoreBackup(case, backup)
    mesh = polyMeshDir(case, rname)
    tmp = mesh.parent / (mr.POLY_MESH + '.restoring')
    if tmp.exists():
        mr._rmTree(tmp)
    mr._copyTree(backup, tmp)
    if mr.treeHash(tmp) != mr.treeHash(backup):
        mr._rmTree(tmp)
        raise mr.MeshRepairError('Restore failed: the copy differs from the backup. polyMesh was not touched.')
    if mesh.exists():
        mr._rmTree(mesh)
    tmp.rename(mesh)
    return mesh


def createdPatches(workflow) -> List[tuple]:
    """``[(patch name, BafflePatchType), ...]`` of every side the workflow creates, in order."""
    out, seen = [], set()
    for b in (workflow.baffles if workflow is not None else ()):
        if not b.name:
            continue
        for name, ptype in ((b.ownerPatch, b.ownerPatchType), (b.neighbourPatch, b.neighbourPatchType)):
            if name and name not in seen:
                seen.add(name)
                out.append((name, ptype))
    return out


def physicalType(name, ptype) -> str:
    from foamflow.coredb.boundary_db import GeometricalType
    from foamflow.openfoam.polymesh.polymesh_loader import defaultBoundaryType
    return defaultBoundaryType(name, GeometricalType(ptype.value)).value


def registerPatches(rname, workflow) -> List[str]:
    """Add each created patch to CoreDB (one transaction); returns the names that were added."""
    from foamflow.coredb import coredb
    added = []
    with coredb.CoreDB() as db:
        for name, ptype in createdPatches(workflow):
            try:
                db.addBoundaryCondition(rname, name, ptype.value, physicalType(name, ptype))
            except FileExistsError:
                continue
            added.append(name)
    return added


@dataclass
class BaffleResult:
    ok: bool = False
    status: str = ''           # 'ok' | 'refused' | 'failed'
    message: str = ''
    returncode: Optional[int] = None
    argv: list = field(default_factory=list)
    backupPath: Optional[Path] = None
    restored: bool = False
    added: list = field(default_factory=list)
    log: str = ''


async def run(case, rname, workflow, runner=None, console=None, existingBackup=mr.EXISTING_REFUSE,
              register=registerPatches) -> BaffleResult:
    """Back up, run createBaffles, restore on failure, register the new patches. Never raises for an
    expected refusal or failure: the outcome is in the result."""
    runner = runner or mr.defaultRunner
    case = Path(case)
    res = BaffleResult(argv=argv(case, rname))
    lines = []

    def emit(text):
        lines.append(text)
        if console is not None:
            console(text)

    def done():
        res.log = '\n'.join(lines)
        return res

    if not createdPatches(workflow) or not getattr(workflow, 'enabled', False):
        res.status, res.message = 'refused', 'There are no baffles to create for this region.'
        emit(res.message)
        return done()
    try:
        res.backupPath = makeBackup(case, rname, existingBackup)
    except mr.MeshRepairError as e:
        res.status, res.message = 'refused', str(e)
        emit(res.message)
        return done()
    emit('Backup: %s -> %s' % (polyMeshDir(case, rname).relative_to(case).as_posix(),
                               res.backupPath.relative_to(case).as_posix()))

    mesh = polyMeshDir(case, rname)
    original = mr.treeHash(mesh)
    emit('$ ' + mr._shell(res.argv))
    try:
        rc = await mr._call(runner, res.argv, case, emit)
        res.returncode = rc
        failure = None if rc in (0, None) else 'exited with code %s' % rc
    except Exception as e:   # noqa: BLE001 - cancelled / crashed utility
        failure = 'did not finish (%s)' % (e or type(e).__name__)

    if failure:
        res.status, res.message = 'failed', '%s %s.' % (PROGRAM, failure)
        if mr.treeHash(mesh) != original:
            restoreBackup(case, res.backupPath, rname)
            res.restored = True
            res.message += ' The polyMesh was restored from the backup.'
        emit(res.message)
        return done()

    res.added = register(rname, workflow)
    res.ok, res.status = True, 'ok'
    res.message = '%s finished. %s' % (
        PROGRAM, ('New patches: %s.' % ', '.join(res.added)) if res.added else 'No new patches to register.')
    emit(res.message)
    return done()

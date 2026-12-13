#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Scale, Translate and Rotate an existing mesh with OpenFOAM v13 ``transformPoints``.

AJ MT, P0-01.  Two faults are fixed here:

* The command.  OpenFOAM 13 ``transformPoints`` takes ONE positional argument, a
  comma-separated list of transformations applied in sequence
  (``applications/utilities/mesh/manipulation/transformPoints/transformPoints.C`` and
  ``createTransforms.H``; ``transformPoints -help`` on build 13-58ed5c2046ef)::

      transformPoints "translate=(1 2 3)"
      transformPoints "scale=(0.001 0.001 0.001)"
      transformPoints "translate=(-1 0 0), Ra=(0 0 1) 90, translate=(1 0 0)"

  The options ``-scale``, ``-translate``, ``-origin`` and ``-rotate-angle`` do not exist
  in v13 ("Invalid option").  ``Ra`` uses the axis as given (``transform.H``: no
  normalisation), so the axis is normalised here.  ``-allRegions`` reads the
  ``regionSolvers`` of ``system/controlDict`` (``setRegionNames.H``), which a case that
  was never generated, or a single-region case, does not have; so each region is named
  with ``-region`` instead.

* The order.  The results were deleted before the utility ran, so a failed or cancelled
  transform left the old mesh with no fields and no monitor history.  Now every
  ``polyMesh/points*`` file of the case (serial and ``processor*``) is copied aside,
  the utility runs, and only after every run succeeded are the results deleted.  A
  failure, a cancel, or a refused result deletion puts the original point bytes back
  (points files that the utility created are removed) and leaves the results alone.
"""

import asyncio
import contextlib
import logging
import math
import os
import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

logger = logging.getLogger(__name__)

UTILITY = 'transformPoints'
POLY_MESH = 'polyMesh'


class TransformInputError(ValueError):
    """The values typed in the Scale, Translate or Rotate dialog cannot be used."""


@dataclass
class TransformOutcome:
    ok: bool = False
    cancelled: bool = False
    message: str = ''


# --------------------------------------------------------------------------- the command

def _number(text, what):
    s = str(text).strip()
    try:
        v = float(s)
    except ValueError:
        raise TransformInputError(f'{what}: "{s}" is not a number.') from None
    if not math.isfinite(v):
        raise TransformInputError(f'{what}: "{s}" is not a finite number.')
    return v


def _vector(values, what):
    values = tuple(values)
    if len(values) != 3:
        raise TransformInputError(f'{what} needs three values (x, y, z).')
    return tuple(_number(v, f'{what} {c}') for v, c in zip(values, 'xyz'))


def _fmt(v):
    """A number as OpenFOAM reads it; never '-0.0'."""
    v = float(v)
    return repr(0.0 if v == 0 else v)


def _vec(v):
    return '(%s)' % ' '.join(_fmt(c) for c in v)


def scaleTransformation(x, y, z):
    factors = _vector((x, y, z), 'Scale factor')
    for f, c in zip(factors, 'xyz'):
        if f <= 0:
            raise TransformInputError(
                f'Scale factor {c} must be greater than zero (zero collapses the mesh and a '
                f'negative factor turns its cells inside out).')
    return 'scale=' + _vec(factors)


def translateTransformation(x, y, z):
    return 'translate=' + _vec(_vector((x, y, z), 'Translation'))


def rotateTransformation(origin, axis, angle):
    o = _vector(origin, 'Origin')
    a = _vector(axis, 'Axis')
    angle = _number(angle, 'Rotation angle')
    length = math.sqrt(sum(c * c for c in a))
    if length == 0 or not math.isfinite(length):
        raise TransformInputError('Axis must not be the zero vector.')
    unit = tuple(c / length for c in a)
    rotate = 'Ra=%s %s' % (_vec(unit), _fmt(angle))
    if not any(o):
        return rotate
    return 'translate=%s, %s, translate=%s' % (_vec(tuple(-c for c in o)), rotate, _vec(o))


def buildTransformation(kind, data):
    """The positional transformation string for 'scale', 'translate' or 'rotate'.
    ``data`` is what the dialog's data() returns.  Raises TransformInputError."""
    if kind == 'scale':
        return scaleTransformation(*data)
    if kind == 'translate':
        return translateTransformation(*data)
    if kind == 'rotate':
        return rotateTransformation(*data)
    raise ValueError(f'unknown mesh transformation {kind!r}')


def regionArguments(regions):
    """One argument tuple per transformPoints run: () for the default region, else
    ('-region', name)."""
    regions = [r for r in (regions or [])]
    if not regions or (len(regions) == 1 and not regions[0]):
        return [()]
    return [('-region', r) for r in regions if r] or [()]


def commandPlan(transformation, caseRoot, regions, np):
    """[(args, parallel)] in run order.  ``parallel`` True runs with the Parallel
    Environment (the processor meshes when np > 1); a decomposed case also has its
    serial mesh in constant/ transformed, as before."""
    plan = []
    for regionArgs in regionArguments(regions):
        args = (transformation, *regionArgs, '-case', caseRoot)
        plan.append((args, np <= 1 or decomposedFor(caseRoot, np)))   # FA-A14-1: -parallel needs the processor dirs
        if np > 1 and decomposedFor(caseRoot, np):
            plan.append((args, False))
    return plan


# --------------------------------------------------------------------------- the points backup

def pointsFiles(caseRoot):
    """Every points file of every polyMesh in the case: constant/, region folders,
    processor folders and time folders (transformPoints writes the points instance it
    finds, which can be a time folder)."""
    caseRoot = Path(caseRoot)
    return sorted(p for p in caseRoot.rglob('points*')
                  if p.parent.name == POLY_MESH and p.is_file())


class PointsSnapshot:
    """The bytes of the case's points files, kept beside the case until discarded."""

    def __init__(self, caseRoot, store, files):
        self.caseRoot = Path(caseRoot)
        self.store = Path(store)
        self.files = files            # relative paths

    @classmethod
    def take(cls, caseRoot):
        caseRoot = Path(caseRoot)
        store = Path(tempfile.mkdtemp(prefix='.foamflow_transform_', dir=caseRoot.parent))
        files = []
        try:
            for p in pointsFiles(caseRoot):
                rel = p.relative_to(caseRoot)
                dst = store / rel
                dst.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(p, dst)
                files.append(rel)
        except BaseException:
            shutil.rmtree(store, ignore_errors=True)
            raise
        return cls(caseRoot, store, files)

    def restore(self):
        """Put every saved points file back byte for byte and remove points files that
        were not there when the snapshot was taken."""
        kept = set(self.files)
        for p in pointsFiles(self.caseRoot):
            if p.relative_to(self.caseRoot) not in kept:
                p.unlink()
        for rel in self.files:
            target = self.caseRoot / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            tmp = target.with_name(target.name + '.foamflow_restoring')
            shutil.copyfile(self.store / rel, tmp)
            os.replace(tmp, target)

    def discard(self):
        shutil.rmtree(self.store, ignore_errors=True)


# --------------------------------------------------------------------------- running

async def defaultRunner(args, caseRoot, parallelRun):
    """Run transformPoints once; returns its exit code.  A cancel stops the process and
    waits (bounded) for it to end before the caller restores the points."""
    from foamflow_core.run import RunParallelUtility, RunUtility
    from foamflow.openfoam import parallel
    if parallelRun:
        cm = RunParallelUtility(UTILITY, *args, cwd=caseRoot, parallel=parallel.getEnvironment())
    else:
        cm = RunUtility(UTILITY, *args, cwd=caseRoot)
    await cm.start()
    try:
        return await cm.wait()
    except asyncio.CancelledError:
        cm.cancel()
        proc = getattr(cm, '_proc', None)
        if proc is not None:
            with contextlib.suppress(Exception):
                await asyncio.wait_for(proc.wait(), 10)
        raise


def _defaultContext():
    from foamflow.coredb import coredb
    from foamflow.openfoam import parallel
    from foamflow.openfoam.file_system import FileSystem
    return FileSystem.caseRoot(), coredb.CoreDB().getRegions(), parallel.getNP()


async def transformMesh(transformation, deleteResults, runner=None, progress=None,
                        caseRoot=None, regions=None, np=None):
    """Transform the mesh points, then delete the results of the old mesh.

    Returns a TransformOutcome.  On failure, cancel (``progress.cancelClicked``) or a
    refused ``deleteResults`` the points are restored and the results are untouched
    (a refused deletion may have removed part of them before it stopped).  A cancel of
    the calling task restores the points and re-raises."""
    if caseRoot is None or regions is None or np is None:
        dRoot, dRegions, dNp = _defaultContext()
        caseRoot = dRoot if caseRoot is None else caseRoot
        regions = dRegions if regions is None else regions
        np = dNp if np is None else np
    runner = runner or defaultRunner
    plan = commandPlan(transformation, caseRoot, regions, np)

    snapshot = await asyncio.to_thread(PointsSnapshot.take, caseRoot)
    userCancel = {'set': False}

    async def runAll():
        for args, parallelRun in plan:
            rc = await runner(args, caseRoot, parallelRun)
            if rc not in (0, None):
                return f'{UTILITY} exited with code {rc}.'
        return None

    from foamflow.core_utils import tasks
    task = tasks.spawn(runAll(), name='transformPoints', report=False)   # awaited below

    def onCancel():
        userCancel['set'] = True
        task.cancel()

    if progress is not None:
        progress.cancelClicked.connect(onCancel)
    try:
        try:
            failure = await task
        except asyncio.CancelledError:
            if not task.done():
                with contextlib.suppress(BaseException):
                    await task
            # synchronous: a second cancel must not stop the restore half-way
            message = _restore(snapshot, 'The transformation was cancelled.')
            if userCancel['set']:
                return TransformOutcome(cancelled=True, message=message)
            raise
        except Exception as ex:   # noqa: BLE001 - the utility could not run
            logger.info('transformPoints failed to run', exc_info=True)
            failure = f'{UTILITY} could not run: {ex}'
        if failure:
            return TransformOutcome(message=await asyncio.to_thread(_restore, snapshot, failure))
        try:
            deleteResults()
        except OSError as ex:
            return TransformOutcome(message=await asyncio.to_thread(
                _restore, snapshot, 'The results of the old mesh could not be removed (%s); the '
                'project directory may be open by another program.' % ex,
                'The original mesh was put back; some results may already be removed.'))
        snapshot.discard()
        return TransformOutcome(ok=True)
    finally:
        if progress is not None:
            with contextlib.suppress(RuntimeError, TypeError):
                progress.cancelClicked.disconnect(onCancel)
            with contextlib.suppress(Exception):
                progress.hideCancelButton()


def _restore(snapshot, failure='', done='The mesh and the results are unchanged.'):
    try:
        snapshot.restore()
    except Exception as ex:   # noqa: BLE001 - say where the original points are
        logger.error('mesh points not restored', exc_info=True)
        return (f'{failure} The original points could not be put back ({ex}); '
                f'they are kept in {snapshot.store}.').strip()
    snapshot.discard()
    return f'{failure} {done}'.strip()



def decomposedFor(caseRoot, np) -> bool:
    """FA-A14-1: the case holds the processor directories an ``np``-way -parallel run needs: processor0 ..
    processor<np-1> (exactly np of them) or a collated processors<np>.  OpenFOAM 13 stops a parallel run
    otherwise (src/OpenFOAM/global/argList/argList.C:886-963)."""
    try:
        np = int(np)
        root = Path(caseRoot)
        if np <= 1 or not root.is_dir():
            return False
        if (root / f'processors{np}').is_dir():
            return True
        names = {p.name for p in root.iterdir() if p.is_dir() and p.name.startswith('processor')}
        uncollated = {n for n in names if n[len('processor'):].isdigit()}
        return uncollated == {f'processor{i}' for i in range(np)}
    except (OSError, TypeError, ValueError):
        return False



def parallelIfDecomposed(caseRoot, environment):
    """FA-A14-1: ``environment`` when the case is decomposed for its np, else None (a serial run)."""
    try:
        np = environment.np() if environment is not None else 1
    except Exception:   # noqa: BLE001
        return None
    return environment if decomposedFor(caseRoot, np) else None

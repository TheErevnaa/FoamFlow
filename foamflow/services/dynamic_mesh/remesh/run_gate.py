"""Capability gate for a moving-body remesh run (WP0a.7).

``check_run`` looks at the generated case on disk (plus the number of ranks the application will use) and returns
every reason the remesh driver cannot run it, each with a short code the user can act on. The application's Run
calls it before anything launches, so an unsupported combination is refused at once with a named reason instead of
failing minutes into the run. Nothing here touches Qt or CoreDB.

What is refused, and where the limit comes from:

* ``formulation``  only ``localWindowRemesh`` is run by the driver (``wholeMeshRigid`` has no driver path);
* ``parallel``     the driver runs serial cases (COMPLICATIONS.md R2, "Parallel (decomposed) cases: not in this round");
* ``regions``      the driver remeshes the single region of ``constant/polyMesh``;
* ``path``         OpenFOAM in WSL rejects a case path with a space (memory note, Phase 7 scratch);
* ``motion``       needs ``rigidBodyMotion`` with at least one body; topology changers, refiners and distributors in
                   the same dynamicMeshDict are not combined with remeshing;
* ``joints``       the three static limits of the rigid-body re-baseline in ``steps`` (unsupported joint type,
                   translation after rotation, rotations about several axes);
* ``physics``      the flow solver module must be one the field transfer is qualified for (``incompressibleFluid``,
                   ``fluid``; ``movingMesh`` for a mesh preview), and transient. Free-surface (VoF) transfer is not
                   qualified (COMPLICATIONS.md, B07);
* ``generator``    the existing eligibility analysis (provenance of the mesh plus the zone rules) says INELIGIBLE;
                   its failing rules and missing items are quoted;
* ``environment``  the WSL OpenFOAM 13 runtime the driver uses is not available.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from typing import Callable, Optional

from foamflow.services.dynamic_mesh.remesh.contracts import Generator, Remeshability

#: flow solver modules the field transfer is qualified for (COMPLICATIONS.md S2: incompressible and compressible)
SUPPORTED_SOLVERS = ('incompressibleFluid', 'fluid')
#: solver module of a mesh preview (the mesh moves, no flow is solved)
MESH_ONLY_SOLVER = 'movingMesh'
#: dynamicMeshDict entries that mean another mesh-changing feature is combined with the motion
_OTHER_MESH_CHANGERS = ('topoChanger', 'distributor', 'repartitioner', 'refiner')


@dataclass(frozen=True)
class Refusal:
    code: str
    reason: str

    def __str__(self) -> str:
        return f'[{self.code}] {self.reason}'


@dataclass
class GateResult:
    refusals: list = field(default_factory=list)
    generator: Generator = Generator.UNKNOWN
    settings: object = None                       # the RemeshSettings read from system/remeshDict

    @property
    def ok(self) -> bool:
        return not self.refusals

    @property
    def codes(self) -> list:
        return [r.code for r in self.refusals]

    def message(self) -> str:
        if self.ok:
            return ''
        return ('Moving-body remeshing cannot run this case, nothing was started:\n'
                + '\n'.join(f'  - {r}' for r in self.refusals))


def _read(path: str) -> str:
    try:
        with open(path, encoding='utf-8', errors='replace') as fh:
            return fh.read()
    except OSError:
        return ''


def _entry(text: str, key: str) -> Optional[str]:
    from foamflow.services.dynamic_mesh.remesh.wsl_runner import get_entry
    return get_entry(text, key)


def _regions(case_dir: str) -> list:
    """Region directories under constant/ that hold their own polyMesh."""
    const = os.path.join(case_dir, 'constant')
    try:
        names = sorted(os.listdir(const))
    except OSError:
        return []
    return [n for n in names if n != 'polyMesh' and os.path.isfile(os.path.join(const, n, 'polyMesh', 'boundary'))]


def _decomposed(case_dir: str) -> bool:
    try:
        return any(re.fullmatch(r'processor\d+', n) and os.path.isdir(os.path.join(case_dir, n))
                   for n in os.listdir(case_dir))
    except OSError:
        return False


def _subdomains(case_dir: str) -> int:
    v = _entry(_read(os.path.join(case_dir, 'system', 'decomposeParDict')), 'numberOfSubdomains')
    try:
        return int(float(v)) if v is not None else 1
    except ValueError:
        return 1


def _check_parallel(case_dir: str, np_: int, out: list) -> None:
    why = []
    if np_ and np_ > 1:
        why.append(f'the project is set to run on {np_} processes')
    if _decomposed(case_dir):
        why.append('the case folder holds decomposed processor directories')
    n = _subdomains(case_dir)
    if n > 1 and np_ and np_ > 1:
        why.append(f'decomposeParDict asks for {n} subdomains')
    if why:
        out.append(Refusal('parallel', 'remeshing runs serial cases only (' + '; '.join(why)
                           + '). Set the number of processes to 1 and reconstruct or remove the processor directories.'))


def _check_environment(case_dir: str, wsl_ok: Callable[[], bool], out: list) -> None:
    if ' ' in os.path.abspath(case_dir):
        out.append(Refusal('path', f'the case path "{case_dir}" contains a space; OpenFOAM in WSL rejects it. '
                                   'Save the project under a path without spaces.'))
    if not wsl_ok():
        out.append(Refusal('environment', 'the WSL OpenFOAM 13 runtime the remesh driver uses is not available.'))


def _check_motion(case_dir: str, out: list) -> None:
    path = os.path.join(case_dir, 'constant', 'dynamicMeshDict')
    if not os.path.isfile(path):
        out.append(Refusal('motion', 'constant/dynamicMeshDict is missing: remeshing needs a rigid-body motion.'))
        return
    try:
        from PyFoam.RunDictionary.ParsedParameterFile import ParsedParameterFile
        d = ParsedParameterFile(path).content
    except Exception as ex:
        out.append(Refusal('motion', f'constant/dynamicMeshDict could not be read: {str(ex)[:120]}'))
        return
    mover = d.get('mover') or {}
    solver = str(mover.get('motionSolver', d.get('motionSolver', '')))
    coeffs = mover.get('rigidBodyMotionCoeffs') or d.get('rigidBodyMotionCoeffs') or {}
    if solver != 'rigidBodyMotion' and not coeffs:
        out.append(Refusal('motion', f'the mesh motion is "{solver or "not rigidBodyMotion"}"; remeshing is '
                                     'built for rigidBodyMotion bodies only.'))
        return
    bodies = coeffs.get('bodies') or {}
    if not bodies:
        out.append(Refusal('motion', 'rigidBodyMotion has no bodies in dynamicMeshDict.'))
        return
    other = sorted(k for k in _OTHER_MESH_CHANGERS if k in d or k in mover)
    if other:
        out.append(Refusal('motion', 'dynamicMeshDict also uses ' + ', '.join(other)
                           + '; remeshing is not combined with other mesh-changing features.'))
    _check_joints(case_dir, out)


def _check_joints(case_dir: str, out: list) -> None:
    # FF-0904: a joint is accepted when the re-baseline can read it (joint_rebase.parse_joint: Px..Rz, Pa, Ra, Pxyz,
    # Rxyz, Rzyx, Ryxz, Rs, floating, composite), which is what steps.rebase_rigid_body runs; several rotation axes
    # are re-based too (rebase_chain). A translation after a rotation stays refused before the run.
    from foamflow.services.dynamic_mesh.remesh import joint_rebase as _jr
    from foamflow.services.dynamic_mesh.remesh.steps import read_dynamic_mesh_bodies
    try:
        bodies = read_dynamic_mesh_bodies(case_dir)
    except Exception:
        return                                           # already reported by _check_motion
    for name, info in bodies.items():
        try:
            elems = _jr.parse_joint(info['raw'].get('joint'))
        except _jr.JointRebaseError as exc:
            out.append(Refusal('joints', f'body {name}: unsupported joint. {exc}'))
            continue
        kinds = ['t' if e.kind == 'P' else 'r' for e in elems]
        if 'r' in kinds and 't' in kinds[kinds.index('r'):]:
            out.append(Refusal('joints', f'body {name}: a translation joint after a rotation joint; '
                                         're-baselining that chain is not supported.'))


def _check_physics(case_dir: str, mesh_only: bool, out: list) -> None:
    control = _read(os.path.join(case_dir, 'system', 'controlDict'))
    if not control:
        out.append(Refusal('physics', 'system/controlDict is missing.'))
        return
    module = (_entry(control, 'solver') or '').strip()
    allowed = SUPPORTED_SOLVERS + ((MESH_ONLY_SOLVER,) if mesh_only else ())
    if module not in allowed:
        what = module or (_entry(control, 'application') or 'unknown')
        out.append(Refusal('physics', f'flow solver "{what}" is not qualified for field transfer after a remesh '
                                      f'(supported: {", ".join(SUPPORTED_SOLVERS)}). Free-surface (VoF), '
                                      'multiphase, reacting and solid solvers are refused.'))
    schemes = _read(os.path.join(case_dir, 'system', 'fvSchemes'))
    ddt = re.search(r'ddtSchemes\s*\{[^}]*?default\s+([A-Za-z]+)', schemes)
    if ddt and ddt.group(1) == 'steadyState':
        out.append(Refusal('physics', 'the case is steady state; a moving body needs a transient solution.'))


def _check_generator(case_dir: str, settings, provider, out: list) -> Generator:
    """The eligibility analysis (provenance plus zone rules) on the case mesh."""
    from foamflow.services.dynamic_mesh.remesh.steps import read_dynamic_mesh_bodies
    from foamflow.services.dynamic_mesh.remesh.contracts import BodySpec
    try:
        bodies = [BodySpec(name=n, patches=i['patches']) for n, i in read_dynamic_mesh_bodies(case_dir).items()]
    except Exception:
        return Generator.UNKNOWN                         # motion problem, already reported
    if provider is None:
        from foamflow.services.dynamic_mesh.remesh.eligibility_provider import RealEligibilityProvider
        from foamflow.services.dynamic_mesh.remesh.case_zones import wall_contact_of; import functools; provider = functools.partial(RealEligibilityProvider(lambda: None).compute, robust=wall_contact_of(settings))  # FA-A77-3
    try:
        view = provider(case_dir, '', bodies, settings.zones)
    except Exception as ex:
        out.append(Refusal('generator', f'the mesh eligibility analysis failed: {str(ex)[:160]}'))
        return Generator.UNKNOWN
    report = view.report
    if report is not None and report.remeshability is Remeshability.INELIGIBLE:
        failed = [f'{r.rule}: {r.detail}' for r in report.rules if not r.passed and r.rule != 'provenance.generator']
        missing = list(report.missing or [])
        detail = '; '.join(failed) or 'the mesh is not remeshable'
        if missing:
            detail += ' (missing: ' + ', '.join(missing) + ')'
        out.append(Refusal('generator', 'mesh eligibility: ' + detail))
    return view.generator


def _origin_path(case_dir) -> str:
    return os.path.join(str(case_dir), 'remesh', 'RUN_ORIGIN.json')


def read_origin(case_dir) -> Optional[Generator]:
    """The generator the run was admitted with, kept once the run has made an event.

    An accepted event replaces ``constant/polyMesh``, so the provenance record (a fingerprint of the mesh it was
    made for) no longer matches it. The run was judged eligible at its start; a resume is judged on that."""
    import json
    try:
        events = os.path.join(str(case_dir), 'remesh', 'events.jsonl')
        if not (os.path.isfile(events) and os.path.getsize(events) > 0):
            return None
        with open(_origin_path(case_dir), encoding='utf-8') as fh:
            return Generator[json.load(fh)['generator']]
    except (OSError, ValueError, KeyError):
        return None


def write_origin(case_dir, generator: Generator) -> None:
    import json
    path = _origin_path(case_dir)
    if os.path.isfile(path):
        return
    os.makedirs(os.path.dirname(path), exist_ok=True)
    from foamflow.core_utils.atomic_io import atomic_write_text  # FA-A61-2: no half file
    atomic_write_text(path, json.dumps({'generator': generator.name}))


def check_run(case_dir, np_: int = 1, *, provider: Optional[Callable] = None,
              wsl_ok: Optional[Callable[[], bool]] = None) -> GateResult:
    """Every reason ``case_dir`` cannot be run by the remesh driver (empty refusals = go).

    ``provider(case_dir, region, bodies, zone_params)`` returns an ``EligibilityView`` (default: the real analysis);
    ``wsl_ok()`` says whether the WSL OpenFOAM runtime is there (default: probe it). Both are injectable for tests.
    """
    case_dir = str(case_dir)
    out: list = []
    res = GateResult(refusals=out)
    if wsl_ok is None:
        from foamflow.services.dynamic_mesh.remesh.wsl_runner import wsl_available
        wsl_ok = wsl_available
    try:
        from foamflow.services.dynamic_mesh.remesh.steps import read_remesh_dict
        settings = read_remesh_dict(case_dir)
    except Exception as ex:
        out.append(Refusal('formulation', f'system/remeshDict is missing or unreadable ({str(ex)[:100]}): '
                                          'moving-body remeshing is not set up for this case.'))
        return res
    from foamflow.base.dynamic_mesh.remesh_settings import RemeshFormulation, RunMode
    res.settings = settings
    if settings.formulation is not RemeshFormulation.LOCAL_WINDOW:
        out.append(Refusal('formulation', f'formulation "{settings.formulation.value}" has no driver path; '
                                          'use localWindowRemesh.'))
        return res
    regions = _regions(case_dir)
    if regions:
        out.append(Refusal('regions', 'the case has several regions (' + ', '.join(regions)
                           + '); remeshing handles a single-region case.'))
    _check_parallel(case_dir, np_, out)
    _check_environment(case_dir, wsl_ok, out)
    _check_motion(case_dir, out)
    _check_physics(case_dir, settings.run_mode == RunMode.MESH_PREVIEW, out)
    origin = read_origin(case_dir)
    res.generator = origin if origin is not None else _check_generator(case_dir, settings, provider, out)
    return res

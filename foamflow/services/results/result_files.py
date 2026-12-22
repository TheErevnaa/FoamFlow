"""W3-B (GFX-E-21 / B-24 / D-28): read-only result-file discovery.

Results views ask this module what exists on disk instead of globbing,
``iterdir``-ing or calling ``FileSystem`` themselves.  Every function here
only reads; nothing creates, moves or deletes a file.  The case root comes
from the facade (``WorkflowAPIFacade.caseRoot``), so a patched or switched
FileSystem root is seen the same way by every caller.

Media/export targets (a user-chosen screenshot or CSV path) are not result
discovery and do not belong here.
"""
from __future__ import annotations

from pathlib import Path

POST_PROCESSING = 'postProcessing'


def case_root():
    """The current case root, exactly as FileSystem reports it (a Path('.')
    stand-in until a case is set -- check has_case())."""
    from foamflow.services.workflow_api_facade import WorkflowAPIFacade
    return WorkflowAPIFacade.caseRoot()


def has_case() -> bool:
    from foamflow.openfoam.file_system import FileSystem
    return FileSystem.hasCase()


def post_processing_root() -> Path:
    """``<case>/postProcessing`` (D-28).  Derived from case_root() rather
    than FileSystem.postProcessingPath so both always name the same case."""
    return Path(case_root()) / POST_PROCESSING


def processor_dir_count(root) -> int:
    """Number of ``processor*`` directories under ``root``."""
    return len([p for p in Path(root).glob('processor*') if p.is_dir()])


def field_is_newest(field_dir, field: str) -> bool:
    """True when ``field_dir/field`` exists and no other file there is newer."""
    target = Path(field_dir) / field
    if not target.is_file():
        return False
    stamp = target.stat().st_mtime
    for path in Path(field_dir).iterdir():
        if path.is_file() and path.name != field and path.stat().st_mtime > stamp:
            return False
    return True


def function_object_files(fo_dir, file_name: str) -> list[Path]:
    """Every ``file_name`` below a function object's output dir (all start
    times), in filesystem order."""
    return list(Path(fo_dir).glob(f'**/{file_name}'))


def output_dirs(pp_root) -> set:
    """postProcessing/<x> and postProcessing/<x>/<y> directories that exist now."""
    pp_root = Path(pp_root)
    dirs = set()
    if not pp_root.is_dir():
        return dirs
    for top in pp_root.iterdir():
        if top.is_dir():
            dirs.add(top)
            try:
                dirs.update(p for p in top.iterdir() if p.is_dir())
            except OSError:
                continue
    return dirs


def series_paths(pp_root) -> list[Path]:
    """Every path below ``pp_root``, sorted (empty when it is not a dir)."""
    pp_root = Path(pp_root)
    if not pp_root.is_dir():
        return []
    return sorted(pp_root.rglob('*'))


def has_restart_sibling(path, name: str) -> bool:
    """True when another start-time dir beside ``path``'s holds ``name``."""
    return any(Path(path).parent.parent.glob(f'*/{name}'))


def has_poly_mesh() -> bool:
    """Whether the case has a polyMesh, exactly as FileSystem.hasPolyMesh
    answers (an error propagates to the caller, as it did before W3-B)."""
    from foamflow.openfoam.file_system import FileSystem
    return FileSystem.hasPolyMesh()


def times() -> list:
    """The time directories FileSystem.times() lists at the case root.  This
    is the on-disk list the no-results viewport state was built on; it is
    not the ResultsContext list (WorkflowAPIFacade.get_times)."""
    from foamflow.openfoam.file_system import FileSystem
    return FileSystem.times()


def written_at(root, time: str, name: str) -> tuple:
    """(the time folder exists, field ``name`` is written there) for case ``root``, serial or decomposed,
    the field in the time folder or one region folder below it (RG-179)."""
    root, time = Path(root), str(time)
    exists = (root / time).is_dir() or any(root.glob(f'processor[0-9]*/{time}'))
    written = exists and any(any(root.glob(p.format(time, name))) for p in (
        '{0}/{1}', '{0}/*/{1}', 'processor[0-9]*/{0}/{1}', 'processor[0-9]*/{0}/*/{1}'))
    return exists, written


def case_path(text, root=None) -> Path:
    """FF-1119o: a plot's stored file path as a path on disk.

    A saved plot may hold case-relative paths (``postProcessing/<fo>/0/x.dat``);
    they are read against the case root (``root``, else case_root()); an
    absolute path is returned unchanged.  The one helper results().plots and the
    Plots editor both use, so a plot the API draws is the plot the editor draws."""
    p = Path(text)
    if p.is_absolute():
        return p
    return Path(case_root() if root is None else root) / p

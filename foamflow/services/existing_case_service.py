"""Disk-only validation and case-first solver resolution for existing cases."""

from __future__ import annotations

import gzip
import logging
from dataclasses import dataclass, field
from pathlib import Path

from PyFoam.RunDictionary.ParsedParameterFile import ParsedParameterFile

from foamflow.openfoam.capability_registry import SolverCommand

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ExistingCaseValidation:
    valid: bool
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()
    regions: tuple[str, ...] = ()
    start_time: str = "0"
    solver: SolverCommand | None = None
    control: dict = field(default_factory=dict)
    field_inventory: tuple[str, ...] = ()

    @property
    def summary(self) -> str:
        return "\n".join(self.errors) if self.errors else "Existing case files are ready."


class ExistingCaseService:
    """Reads only the OpenFOAM case tree; never consults CoreDB/GUI state."""

    @staticmethod
    def has_minimum_disk_evidence(root: Path | None) -> bool:
        if not root:
            return False
        root = Path(root)
        return (root / "system" / "controlDict").is_file() and (root / "constant").is_dir()

    @staticmethod
    def _parse(path: Path):
        return ParsedParameterFile(str(path), debug=False).content

    @staticmethod
    def _regions(root: Path) -> tuple[str, ...]:
        region_file = root / "constant" / "regionProperties"
        if region_file.is_file():
            try:
                data = ExistingCaseService._parse(region_file)
                raw = data.get("regions", [])
                names: list[str] = []
                if isinstance(raw, dict):
                    for value in raw.values():
                        if isinstance(value, (list, tuple)):
                            names.extend(str(item) for item in value)
                elif isinstance(raw, (list, tuple)):
                    for value in raw:
                        if isinstance(value, (list, tuple)):
                            names.extend(str(item) for item in value)
                if names:
                    return tuple(dict.fromkeys(names))
            except Exception:
                logger.debug("Could not parse regionProperties", exc_info=True)
        inferred = [p.name for p in (root / "constant").iterdir()
                    if p.is_dir() and (p / "polyMesh").is_dir()]
        return tuple(sorted(inferred)) or ("",)

    @staticmethod
    def resolve_solver(control: dict, gui_fallback=None) -> tuple[SolverCommand | None, tuple[str, ...]]:
        warnings: list[str] = []
        application = str(control.get("application", "") or "").strip()
        solver = str(control.get("solver", "") or "").strip()
        sub_solver = str(control.get("subSolver", "") or "").strip()
        if application == "foamMultiRun":
            return SolverCommand("foamMultiRun", controldict_application="foamMultiRun"), ()
        if application == "foamRun":
            # ``subSolver`` configures the functions wrapper inside controlDict;
            # the executable command remains ``foamRun -solver functions``.
            module = solver or sub_solver
            if module:
                return SolverCommand("foamRun", module, controldict_application="foamRun"), ()
            return None, ("application foamRun requires a solver module in controlDict.",)
        if application:
            return SolverCommand(application, controldict_application=application), ()
        if gui_fallback is not None:
            command = gui_fallback()
            warnings.append("controlDict has no application entry; using the FoamFlow solver selection.")
            return command, tuple(warnings)
        return None, ("controlDict has no application entry and no solver fallback is available.",)

    @staticmethod
    def _field_files(time_dir: Path) -> list[Path]:
        return [path for path in time_dir.iterdir()
                if path.is_file() and not path.name.startswith(".")] if time_dir.is_dir() else []

    @staticmethod
    def _is_binary_field(path: Path) -> bool:
        opener = gzip.open if path.suffix == ".gz" else open
        try:
            with opener(path, "rb") as stream:
                head = stream.read(4096)
            return b"format" in head and b"binary" in head
        except OSError:
            return False

    @staticmethod
    def _time_folder_name(root: Path, start_time: str) -> str:
        """The folder whose time equals ``start_time`` (``0.500`` for ``0.5``), else ``start_time``."""
        if (root / start_time).is_dir():
            return start_time
        try:
            wanted = float(start_time)
        except ValueError:
            return start_time
        for path in root.iterdir():
            if not path.is_dir():
                continue
            try:
                if float(path.name) == wanted:
                    return path.name
            except ValueError:
                continue
        return start_time

    @classmethod
    def validate_existing_case(cls, root: Path, gui_fallback=None) -> ExistingCaseValidation:
        root = Path(root)
        errors: list[str] = []
        warnings: list[str] = []
        inventory: list[str] = []
        for directory in ("system", "constant"):
            if not (root / directory).is_dir():
                errors.append(f"Missing required directory: {directory}/")
        control_path = root / "system" / "controlDict"
        control: dict = {}
        if not control_path.is_file():
            errors.append("Missing required dictionary: system/controlDict")
        else:
            try:
                control = dict(cls._parse(control_path))
            except Exception as exc:
                errors.append(f"Cannot parse system/controlDict: {exc}")
        command, solver_notes = cls.resolve_solver(control, gui_fallback)
        warnings.extend(solver_notes)
        if command is None:
            errors.append("The solver executable could not be resolved from system/controlDict.")
        regions = cls._regions(root) if (root / "constant").is_dir() else ("",)
        for region in regions:
            prefix = Path(region) if region else Path()
            for name in ("fvSchemes", "fvSolution"):
                path = root / "system" / prefix / name
                if not path.is_file():
                    errors.append(f"Missing required dictionary: {path.relative_to(root).as_posix()}")
            mesh = root / "constant" / prefix / "polyMesh"
            if not ((mesh / "boundary").is_file() or (mesh / "boundary.gz").is_file()):
                errors.append(f"Missing mesh boundary: {(mesh / 'boundary').relative_to(root).as_posix()}")
        start_time = str(control.get("startTime", "0") or "0")
        if str(control.get("startFrom", "")) == "latestTime":
            candidates = []
            for path in root.iterdir():
                if not path.is_dir():
                    continue
                try:
                    candidates.append((float(path.name), path.name))
                except ValueError:
                    continue
            if candidates:
                start_time = max(candidates)[1]
        else:
            # T3-30: OpenFOAM matches the start time numerically ("0.5" reads 0.500/);
            # the folder of another time, such as 0/, is never a stand-in.
            start_time = cls._time_folder_name(root, start_time)
        for region in regions:
            time_dir = root / start_time / region if region else root / start_time
            fields = cls._field_files(time_dir)
            inventory.extend(path.relative_to(root).as_posix() for path in fields)
            if not fields:
                label = time_dir.relative_to(root).as_posix()
                errors.append(f"Initial field directory is missing or empty: {label}/")
            for field_path in fields:
                if cls._is_binary_field(field_path):
                    continue
                try:
                    cls._parse(field_path)
                except Exception as exc:
                    errors.append(f"Cannot parse field {field_path.relative_to(root).as_posix()}: {exc}")
        if command and command.is_multi_run:
            region_solvers = control.get("regionSolvers")
            if not isinstance(region_solvers, dict) or not region_solvers:
                errors.append("foamMultiRun requires a non-empty regionSolvers dictionary.")
            elif regions != ("",):
                missing = [name for name in regions if name not in region_solvers]
                if missing:
                    errors.append("regionSolvers is missing region(s): " + ", ".join(missing))
        return ExistingCaseValidation(not errors, tuple(errors), tuple(warnings),
                                      regions, start_time, command, control,
                                      tuple(sorted(inventory)))

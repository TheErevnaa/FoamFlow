#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Case management tools for v13 workflow.

Provides restart, clean, and case management utilities that work
with both NextFOAM and OpenFOAM Foundation v13 backends.
"""

import re
import shutil
from pathlib import Path
from typing import Optional



class CaseTools:
    """Utility class for common case management operations."""

    @staticmethod
    def get_time_directories(case_path: Path) -> list[str]:
        """List all time directories in the case, sorted numerically.

        Returns:
            Sorted list of time directory names (e.g. ['0', '100', '200']).
        """
        time_dirs = []
        for d in case_path.iterdir():
            if d.is_dir():
                try:
                    float(d.name)
                    time_dirs.append(d.name)
                except ValueError:
                    continue
        return sorted(time_dirs, key=float)

    @staticmethod
    def get_latest_time(case_path: Path) -> Optional[str]:
        """Get the latest time directory name.

        Returns:
            The latest time directory name, or None if no time dirs exist.
        """
        times = CaseTools.get_time_directories(case_path)
        return times[-1] if times else None

    @staticmethod
    def clean_intermediate_times(case_path: Path,
                                  keep_zero: bool = True,
                                  keep_latest: bool = True) -> int:
        """Remove intermediate time directories.

        FA-A57-1: the start time is the earliest time folder (a case that
        starts at t=100 keeps 100, not only '0'), and the same times are
        removed from every processorN folder so the decomposed and the
        serial results stay in step.

        Args:
            case_path: Path to the OpenFOAM case.
            keep_zero: If True, keep the start (earliest) time directory.
            keep_latest: If True, keep the latest time directory.

        Returns:
            Number of time names removed.
        """
        parents = [case_path] + sorted(
            d for d in case_path.iterdir()
            if d.is_dir() and re.fullmatch(r'processor[0-9]+', d.name))
        times = sorted({t for parent in parents
                        for t in CaseTools.get_time_directories(parent)}, key=float)
        if not times:
            return 0

        keep = set()
        if keep_zero:
            keep.add(times[0])
        if keep_latest:
            keep.add(times[-1])

        removed = 0
        for t in times:
            if t in keep:
                continue
            for parent in parents:
                if (parent / t).is_dir():
                    shutil.rmtree(parent / t, ignore_errors=True)
            removed += 1

        return removed

    @staticmethod
    def clean_post_processing(case_path: Path) -> bool:
        """Remove the postProcessing directory.

        Returns:
            True if directory was removed.
        """
        pp_dir = case_path / 'postProcessing'
        if pp_dir.is_dir():
            shutil.rmtree(pp_dir, ignore_errors=True)
            return True
        return False

    @staticmethod
    def ensure_foam_file(case_path: Path) -> Path:
        """Create the .foam file for ParaView compatibility.

        Returns:
            Path to the .foam file.
        """
        foam_file = case_path / 'case.foam'
        foam_file.touch(exist_ok=True)
        return foam_file

    @staticmethod
    def ensure_openfoam_file(case_path: Path) -> Path:
        """Create the .OpenFOAM file for parallel case visualization.

        Returns:
            Path to the .OpenFOAM file.
        """
        openfoam_file = case_path / f'{case_path.name}.OpenFOAM'
        openfoam_file.touch(exist_ok=True)
        return openfoam_file

    @staticmethod
    def has_processor_dirs(case_path: Path) -> bool:
        """Check if case has processor directories (parallel run)."""
        return any(
            d.name.startswith('processor')
            for d in case_path.iterdir()
            if d.is_dir()
        )

#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Parse checkMesh output into structured quality metrics.

This module provides a comprehensive parser for OpenFOAM's ``checkMesh``
utility output. It works with v13 since the
output format is stable across versions.

Usage::

    from foamflow.openfoam.mesh_quality import MeshQualityParser

    output = run_check_mesh(...)            # stdout as str
    results = MeshQualityParser.parse(output)
    # results['cells'] -> 125000
    # results['mesh_ok'] -> True
    # results['max_non_orthogonality'] -> 42.3
"""

import re
from dataclasses import dataclass, field
from typing import Optional


# ── Quality thresholds (OpenFOAM defaults) ────────────────────────────
# These are used to flag warnings in the GUI.

_THRESHOLDS = {
    'max_non_orthogonality': 70.0,   # degrees
    'max_skewness': 4.0,
    'max_aspect_ratio': 1000.0,
}


@dataclass
class MeshQualityResult:
    """Structured result from checkMesh."""

    # Topology
    cells: int = 0
    faces: int = 0
    points: int = 0
    internal_faces: int = 0
    boundary_patches: int = 0

    # Geometry
    max_non_orthogonality: Optional[float] = None
    avg_non_orthogonality: Optional[float] = None
    max_skewness: Optional[float] = None
    max_aspect_ratio: Optional[float] = None
    min_volume: Optional[float] = None
    max_volume: Optional[float] = None
    min_face_area: Optional[float] = None
    max_face_area: Optional[float] = None

    # Overall
    mesh_ok: bool = False
    warnings: list = field(default_factory=list)

    def quality_flags(self) -> dict[str, str]:
        """Return a {metric: status} dict for GUI display.

        Status is one of: 'ok', 'warning', 'error'.
        """
        flags = {}

        if self.max_non_orthogonality is not None:
            if self.max_non_orthogonality > _THRESHOLDS['max_non_orthogonality']:
                flags['max_non_orthogonality'] = 'error'
            elif self.max_non_orthogonality > 40.0:
                flags['max_non_orthogonality'] = 'warning'
            else:
                flags['max_non_orthogonality'] = 'ok'

        if self.max_skewness is not None:
            if self.max_skewness > _THRESHOLDS['max_skewness']:
                flags['max_skewness'] = 'error'
            elif self.max_skewness > 2.0:
                flags['max_skewness'] = 'warning'
            else:
                flags['max_skewness'] = 'ok'

        if self.max_aspect_ratio is not None:
            if self.max_aspect_ratio > _THRESHOLDS['max_aspect_ratio']:
                flags['max_aspect_ratio'] = 'error'
            elif self.max_aspect_ratio > 10.0:
                flags['max_aspect_ratio'] = 'warning'
            else:
                flags['max_aspect_ratio'] = 'ok'

        if self.min_volume is not None:
            flags['min_volume'] = 'error' if self.min_volume <= 0 else 'ok'

        flags['overall'] = 'ok' if self.mesh_ok else 'error'
        return flags


class MeshQualityParser:
    """Parse checkMesh output for quality metrics.

    Compatible with OpenFOAM Foundation v13.
    The output format is stable across versions.
    """

    _PATTERNS = {
        'cells': re.compile(r'^\s+cells:\s+(\d+)', re.MULTILINE),
        'faces': re.compile(r'^\s+faces:\s+(\d+)', re.MULTILINE),
        'points': re.compile(r'^\s+points:\s+(\d+)', re.MULTILINE),
        'internal_faces': re.compile(
            r'^\s+internal faces:\s+(\d+)', re.MULTILINE),
        'boundary_patches': re.compile(
            r'^\s+boundary patches:\s+(\d+)', re.MULTILINE),
        'max_non_orthogonality': re.compile(
            r'Mesh non-orthogonality Max:\s*([\d.]+)'),
        'avg_non_orthogonality': re.compile(
            r'average:\s*([\d.]+)'),
        'max_skewness': re.compile(
            r'Max skewness\s*=\s*([\d.]+)'),
        'max_aspect_ratio': re.compile(
            r'Max aspect ratio\s*=\s*([\d.]+)'),
        'min_volume': re.compile(
            r'Min volume\s*=\s*([\d.eE+-]+?)\.[\s\)]'),
        'max_volume': re.compile(
            r'Max volume\s*=\s*([\d.eE+-]+?)\.[\s\)]'),
        'min_face_area': re.compile(
            r'Min(?:imum)? face area\s*=\s*([\d.eE+-]+?)\.[\s\)]'),
        'max_face_area': re.compile(
            r'Max(?:imum)? face area\s*=\s*([\d.eE+-]+?)\.[\s\)]'),
        'mesh_ok': re.compile(r'Mesh OK'),
    }

    @classmethod
    def parse(cls, output: str) -> MeshQualityResult:
        """Parse checkMesh stdout into a MeshQualityResult.

        Args:
            output: The complete stdout from ``checkMesh``.

        Returns:
            A MeshQualityResult with all extracted metrics.
        """
        result = MeshQualityResult()

        for key, pattern in cls._PATTERNS.items():
            match = pattern.search(output)
            if match:
                if key == 'mesh_ok':
                    result.mesh_ok = True
                elif key in ('cells', 'faces', 'points',
                             'internal_faces', 'boundary_patches'):
                    setattr(result, key, int(match.group(1)))
                else:
                    setattr(result, key, float(match.group(1)))

        # Collect warning lines
        for line in output.splitlines():
            if '***' in line:
                result.warnings.append(line.strip())

        return result

    @classmethod
    def parse_multi_region(cls, output: str) -> dict[str, MeshQualityResult]:
        """Parse multi-region checkMesh output.

        Splits the output by region headers and parses each independently.

        Returns:
            A dict mapping region name -> MeshQualityResult.
        """
        # Split by region header pattern: "Checking geometry for region <name>"
        region_pattern = re.compile(
            r'Checking geometry for region (\S+)')
        regions = {}
        current_region = ''
        current_lines = []

        for line in output.splitlines():
            m = region_pattern.search(line)
            if m:
                # Save previous region
                if current_lines:
                    regions[current_region] = cls.parse('\n'.join(current_lines))
                current_region = m.group(1)
                current_lines = [line]
            else:
                current_lines.append(line)

        # Save last region
        if current_lines:
            if current_region:
                regions[current_region] = cls.parse('\n'.join(current_lines))
            elif not regions:
                # Single region — no region headers found
                regions[''] = cls.parse(output)

        return regions

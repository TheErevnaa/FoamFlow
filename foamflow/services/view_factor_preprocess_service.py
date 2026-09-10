#!/usr/bin/env python
# -*- coding: utf-8 -*-

import asyncio
import subprocess
from foamflow.openfoam.file_system import FileSystem
from foamflow.openfoam.system.face_agglomerate_dict import FaceAgglomerateDict


class ViewFactorPreprocessService:
    """Manages constant/boundaryRegion/ and viewFactor preprocessing tool runs."""

    @classmethod
    def write_agglomerate_dict(cls, region: str):
        """Write system/faceAgglomerateDict."""
        writer = FaceAgglomerateDict(region)
        writer.build()
        writer.write()

    @classmethod
    async def run_preprocessing_async(cls, region: str) -> dict:
        """Async wrapper: runs the blocking preprocessing in a worker thread.

        Always prefer this from GUI/event-loop code — the underlying tools
        (faceAgglomerate, viewFactorsGen) can run for minutes and would
        freeze the UI if called synchronously.
        """
        return await asyncio.to_thread(cls.run_preprocessing, region)

    @classmethod
    def run_preprocessing(cls, region: str) -> dict:
        """Run faceAgglomerate and viewFactorsGen tools (BLOCKING).

        Do not call directly from the UI thread — use
        run_preprocessing_async() instead.
        Returns log details and status checks.
        """
        # Ensure dict file is written
        cls.write_agglomerate_dict(region)

        case_root = FileSystem.caseRoot()
        log_out = []
        success = True

        # Run faceAgglomerate
        try:
            cmd = ["faceAgglomerate", "-region", region]
            log_out.append(f"Executing: {' '.join(cmd)}")
            res = subprocess.run(cmd, cwd=str(case_root), capture_output=True, text=True, check=True)
            log_out.append(res.stdout)
        except Exception as e:
            success = False
            log_out.append(f"faceAgglomerate failed: {e}")

        # Run viewFactorsGen if faceAgglomerate succeeded
        if success:
            try:
                cmd = ["viewFactorsGen", "-region", region]
                log_out.append(f"Executing: {' '.join(cmd)}")
                res = subprocess.run(cmd, cwd=str(case_root), capture_output=True, text=True, check=True)
                log_out.append(res.stdout)
            except Exception as e:
                success = False
                log_out.append(f"viewFactorsGen failed: {e}")

        return {
            'success': success,
            'log': "\n".join(log_out)
        }

    @classmethod
    def validate_artifacts(cls, region: str) -> bool:
        """Check for existence of view-factor geometry files."""
        # OpenFOAM generates:
        # constant/<region>/boundaryRegion/finalAgglom
        # constant/<region>/boundaryRegion/subMap
        # constant/<region>/boundaryRegion/constructMap
        # constant/<region>/boundaryRegion/globalFaceFaces
        # constant/<region>/boundaryRegion/F
        boundary_dir = FileSystem.caseRoot() / "constant" / region / "boundaryRegion"
        
        required_files = [
            "finalAgglom",
            "subMap",
            "constructMap",
            "globalFaceFaces",
            "F"
        ]

        if not boundary_dir.is_dir():
            return False

        for f in required_files:
            fp = boundary_dir / f
            if not fp.is_file():
                return False

        return True

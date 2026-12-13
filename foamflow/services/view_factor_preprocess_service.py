#!/usr/bin/env python
# -*- coding: utf-8 -*-

from foamflow.openfoam.file_system import FileSystem


class ViewFactorPreprocessService:
    """The viewFactor preprocessing artifacts of a case."""

    # FA-RA-1: the two utilities run in CaseGenerator._runViewFactorPreprocessing
    # (the OpenFOAM environment runner); the plain-subprocess runner that had no
    # caller is gone.

    # FA-RA-2: what viewFactor MUST_READs, each an IOobject(name,
    # mesh.facesInstance(), mesh): constant/<region>/<name> (region0:
    # constant/<name>). OpenFOAM 13 viewFactor.C:87-157 (subMap, constructMap,
    # constructMapDim, F, globalFaceFaces) and :244-252 (finalAgglom); written by
    # faceAgglomerate.C:68-80 and viewFactorsGen.C.
    REQUIRED_ARTIFACTS = ("finalAgglom", "subMap", "constructMap", "constructMapDim",
                          "F", "globalFaceFaces")

    @classmethod
    def missing_artifacts(cls, region: str) -> list:
        """The viewFactor artifacts not found for `region` (serial or processor0)."""
        root = FileSystem.caseRoot()
        places = [root / "constant" / region, root / "processor0" / "constant" / region]
        found = [p for p in places if p.is_dir()]
        best = []
        for place in found or places[:1]:
            missing = [f for f in cls.REQUIRED_ARTIFACTS if not (place / f).is_file()]
            if not missing:
                return []
            best = missing if not best or len(missing) < len(best) else best
        return best

    @classmethod
    def validate_artifacts(cls, region: str) -> bool:
        """True when every view-factor artifact viewFactor reads is present."""
        return not cls.missing_artifacts(region)

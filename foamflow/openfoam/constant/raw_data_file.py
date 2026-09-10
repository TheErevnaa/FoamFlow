# -*- coding: utf-8 -*-
import shutil
from pathlib import Path

from foamflow.openfoam.file_system import FileSystem


class RawDataFile:
    """Copies an external data file into the case's constant/ directory.

    Follows the build().write() protocol used by the case generator, but
    copies a user-supplied file verbatim instead of generating content.
    Typical uses: reaction mechanism files, thermodynamic data tables.
    """

    def __init__(self, src: str, target_name: str, region: str = ''):
        self._src = Path(src)
        self._region = region
        self._target_name = target_name

    @property
    def path(self) -> Path:
        return self._target_path()

    def _target_path(self) -> Path:
        from foamflow_core.openfoam.constants import Directory
        # A 'system/'-prefixed target roots at the case system directory
        # (function-object / utility dicts, e.g. pipeBend's
        # populationBalanceSetPhaseSizeDistribution); everything else lands
        # in constant/<region>/ as before.
        target = Path(self._target_name)
        if target.parts and target.parts[0] in (Directory.SYSTEM_DIRECTORY_NAME, 'validation'):
            return (FileSystem.caseRoot()
                    / target.parts[0]
                    / self._region
                    / Path(*target.parts[1:]))
        return (FileSystem.caseRoot()
                / Path(Directory.CONSTANT_DIRECTORY_NAME)
                / self._region
                / self._target_name)

    def build(self):
        return self

    def write(self):
        if not self._src.is_file():
            return
        target = self._target_path()
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(str(self._src), str(target))

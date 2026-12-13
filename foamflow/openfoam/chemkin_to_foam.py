# -*- coding: utf-8 -*-
"""CHEMKIN to OpenFOAM conversion service.

Provides a backend service for validating, copying, normalizing, and converting
CHEMKIN files into OpenFOAM v13-readable mechanism files.
"""
import logging
import shutil
from pathlib import Path

logger = logging.getLogger(__name__)


class ChemkinConversionError(Exception):
    """Raised when CHEMKIN conversion fails."""
    pass


class ChemkinToFoam:
    """Service for converting CHEMKIN files to OpenFOAM format (FF-0046: staged into <case>/chemkin/; see the note at the end of the class)."""

    def __init__(self, case_dir: str):
        self._case_dir = Path(case_dir)
        self._chemkin_dir = self._case_dir / 'constant' / 'chemkin'
        self._log = []; self._chemkin_dir = self._case_dir / self.CHEMKIN_DIR_NAME  # FF-0046: the staging dir is <case>/chemkin/, the one build_command names; this replaces the line above

    @property
    def log(self) -> list:
        return self._log

    def validate_sources(self, chem_file: str, thermo_file: str, transport_file: str = '') -> list:
        """Validate that source CHEMKIN files exist.
        
        Returns list of error strings (empty = valid).
        """
        errors = []
        if not chem_file or not Path(chem_file).is_file():
            errors.append(f'Chemistry file not found: {chem_file}')
        if not thermo_file or not Path(thermo_file).is_file():
            errors.append(f'Thermo file not found: {thermo_file}')
        # FA-RD-7: chemkinToFoam takes the transport file as a required
        # argument (chemkinToFoam.C:49) and reads one sub-dictionary per
        # specie from it (chemkinReader.C:781, chemkinLexer.L:666), so the
        # conversion cannot run without one.
        if not transport_file:
            errors.append("Transport file is required: chemkinToFoam reads "
                          "each specie's transport from it.")
        elif not Path(transport_file).is_file():
            errors.append(f'Transport file not found: {transport_file}')
        return errors

    def copy_sources(self, chem_file: str, thermo_file: str, transport_file: str = ''):
        """Copy source CHEMKIN files into the case chemkin directory (FF-0046: `<case>/chemkin/`, the directory `build_command` names)."""
        self._chemkin_dir.mkdir(parents=True, exist_ok=True)
        
        shutil.copy2(chem_file, str(self._chemkin_dir / Path(chem_file).name))
        shutil.copy2(thermo_file, str(self._chemkin_dir / Path(thermo_file).name))
        if transport_file and Path(transport_file).is_file():
            shutil.copy2(transport_file, str(self._chemkin_dir / Path(transport_file).name))

    def normalize_crlf(self):
        """Normalize Windows CRLF line endings to Unix LF in copied CHEMKIN files."""
        if not self._chemkin_dir.exists():
            return
        for f in self._chemkin_dir.iterdir():
            if f.is_file():
                try:
                    content = f.read_bytes()
                    if b'\r\n' in content:
                        content = content.replace(b'\r\n', b'\n')
                        f.write_bytes(content)
                        self._log.append(f'Normalized CRLF in {f.name}')
                except Exception as e:
                    self._log.append(f'Warning: Could not normalize {f.name}: {e}')

    def build_command(self, chem_file_name: str, thermo_file_name: str,
                     transport_file_name: str = 'transportProperties',
                     reactions_target: str = 'reactions',
                     thermo_target: str = 'speciesThermo') -> str:
        """Build the chemkinToFoam command string (FF-0046: the source arguments derive from `_chemkin_dir` through `_staged`)."""
        return (
            f'chemkinToFoam '
            f'{self._staged(chem_file_name)} '
            f'{self._staged(thermo_file_name)} '
            f'{self._staged(transport_file_name)} '
            f'constant/{reactions_target} '
            f'{self.CHEMKIN_DIR_NAME}/{thermo_target}'  # FA-RD-6: import-only, never a case file
        )

    # -- b25-salvage: FF-0046 re-landed from e9044cce, appended at the end of
    # the class so that no line the register cites moves.
    #
    # FF-0046. The staging directory used to be `constant/chemkin/` while
    # `build_command` named `chemkin/` and the generator ran that command from
    # the case root, so the conversion could never open its own arguments and
    # the whole importer -- dialog, preview and validator -- had never worked
    # once. `chemkin/` at the case root is the right one of the two: v13's own
    # tutorials keep these sources there
    # (`tutorials/multicomponentFluid/DLR_A_LTS/chemkin/`), which is what
    # `build_command`, `check_outputs` and the preview text were all written
    # against. The name now lives in ONE place and `build_command` derives its
    # argument prefix from the directory rather than spelling it again, so a
    # later move takes both halves with it.

    #: Case-root-relative directory the sources are staged into. One copy: the
    #: command's arguments are derived from it, not typed beside it.
    CHEMKIN_DIR_NAME = 'chemkin'

    @property
    def chemkin_dir(self) -> Path:
        """Where `copy_sources` writes, and what `build_command` reads from."""
        return self._chemkin_dir

    def _staged(self, name: str) -> str:
        """One staged source file, addressed the way the command must name it.

        Relative to the case root, because
        `CaseGenerator._runChemkinConversion`
        runs `chemkinToFoam` with `cwd=caseRoot`.
        """
        return (self._chemkin_dir.relative_to(self._case_dir)
                / name).as_posix()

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
    """Service for converting CHEMKIN files to OpenFOAM format."""

    def __init__(self, case_dir: str):
        self._case_dir = Path(case_dir)
        self._chemkin_dir = self._case_dir / 'constant' / 'chemkin'
        self._log = []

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
        if transport_file and not Path(transport_file).is_file():
            errors.append(f'Transport file not found: {transport_file}')
        return errors

    def copy_sources(self, chem_file: str, thermo_file: str, transport_file: str = ''):
        """Copy source CHEMKIN files into the case chemkin directory."""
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
        """Build the chemkinToFoam command string."""
        return (
            f'chemkinToFoam '
            f'chemkin/{chem_file_name} '
            f'chemkin/{thermo_file_name} '
            f'chemkin/{transport_file_name} '
            f'constant/{reactions_target} '
            f'constant/{thermo_target}'
        )

    def check_outputs(self, reactions_target: str = 'reactions',
                     thermo_target: str = 'speciesThermo') -> dict:
        """Check if conversion outputs exist.
        
        Returns dict with 'reactions_exists' and 'thermo_exists' booleans.
        """
        return {
            'reactions_exists': (self._case_dir / 'constant' / reactions_target).is_file(),
            'thermo_exists': (self._case_dir / 'constant' / thermo_target).is_file(),
        }

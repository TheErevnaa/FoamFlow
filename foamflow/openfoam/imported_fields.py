#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""Initialise a field from an existing solution directory.

Some cases do not start from uniform values. `pitzDailyScalarTransport`
transports a scalar on a FROZEN velocity flux lifted out of a converged
pitzDaily run: its `0/phi` is 24170 face fluxes with `location "287"` still in
the header. No combination of initial-value controls can express that, and
letting the solver rebuild phi from `linearInterpolate(U) & Sf` gives a
different, non-conservative flux -- so the transported solution changes.

The import is deliberately a RE-EMIT rather than a file copy:

* the header must be corrected. `location` names the time directory a field
  belongs to, and carrying `"287"` into `0/` is wrong on its face.
* a byte-identical copy is indistinguishable from a tutorial file that merely
  survived generation. Re-emitting under FoamFlow's own header makes the import
  visible as a deliberate act -- which is what the strict harness's
  identical-to-backup scrub is there to test for.

The PAYLOAD (everything after the header) is preserved byte for byte. Parsing
24170 floats and printing them back would silently re-round every value.
"""
import gzip
import logging
import re
from pathlib import Path

from foamflow.openfoam.file_system import FileSystem

logger = logging.getLogger(__name__)

# `FoamFile { ... }` plus the banner ahead of it. Everything after the closing
# brace is the payload and is copied verbatim.
_HEADER_RE = re.compile(r'\AFoamFile\s*\{[^{}]*\}', re.S)
_BANNER_RE = re.compile(r'\A\s*/\*.*?\*/\s*', re.S)
_SEPARATOR_RE = re.compile(r'\A//\s*(?:\*\s*)+//\s*')

_FOAM_BANNER = r'''/*--------------------------------*- C++ -*----------------------------------*\
  =========                 |
  \\      /  F ield         | OpenFOAM: The Open Source CFD Toolbox
   \\    /   O peration     | Website:  https://openfoam.org
    \\  /    A nd           | Version:  13
     \\/     M anipulation  |
\*---------------------------------------------------------------------------*/
'''


class ImportedFieldError(Exception):
    """The named source field cannot be imported."""


def _split_header(text: str):
    """(header dict, payload) for an OpenFOAM field file."""
    body = _BANNER_RE.sub('', text)
    match = _HEADER_RE.match(body)
    if not match:
        raise ImportedFieldError('no FoamFile header')
    header = {}
    # FA-A80-5: keys are read inside the braces, one per line; the old
    # pattern let `FoamFile {` swallow the first key (often `format`).
    inner = match.group(0)[match.group(0).index('{') + 1:-1]
    for key, value in re.findall(r'^[ \t]*(\w+)[ \t]+([^;\n]+);', inner, re.M):
        header[key] = value.strip()
    return header, body[match.end():]


def source_field_path(directory: Path, name: str) -> Path:
    """<directory>/<name>, or <name>.gz when only the compressed file is there.

    OpenFOAM reads `<name>.gz` wherever it would read <name> (IFstream.C:58-67
    falls back to the .gz file), so a precursor shipped compressed
    (channel395 0/*.gz) is a valid source (GG-304)."""
    plain = Path(directory) / name
    if plain.is_file():
        return plain
    compressed = Path(directory) / (name + '.gz')
    return compressed if compressed.is_file() else plain


def source_field_exists(directory: Path, name: str) -> bool:
    return source_field_path(directory, name).is_file()


class ImportedField:
    """One field re-emitted from `sourceDirectory` into the start-time directory.

    Registered by CaseGenerator alongside the ordinary field writers, so it
    obeys the same `build().write()` contract.
    """

    def __init__(self, rname: str, time: str, fieldName: str, sourceDirectory: str):
        self._rname = rname
        self._time = str(time)
        self._fieldName = fieldName
        self._sourceDirectory = sourceDirectory
        self._text = None

    def sourcePath(self) -> Path:
        directory = Path(self._sourceDirectory).expanduser()
        if not directory.is_absolute():   # FA-A80-10: relative to the case, as Map fields does
            directory = Path(FileSystem.caseRoot()) / directory
        return source_field_path(directory, self._fieldName)

    def fullPath(self) -> Path:
        return (FileSystem.caseRoot() / self._time / self._rname / self._fieldName)

    def build(self):
        if self._text is not None:
            return self
        source = self.sourcePath()
        if not source.is_file():
            raise ImportedFieldError(
                f"cannot import field '{self._fieldName}': "
                f"{source} does not exist")
        try:
            if source.suffix == '.gz':
                # FA-A80-5: latin-1 maps every byte to one character, so a
                # binary payload round-trips unchanged.
                with gzip.open(source, 'rt', encoding='latin-1', newline='') as f:
                    raw = f.read()
            else:
                raw = source.read_bytes().decode('latin-1')
        except OSError as exc:
            raise ImportedFieldError(
                f"cannot read '{source}': {exc}") from exc
        header, payload = _split_header(raw)
        # The source carries its own `// * * * //` separator right after the
        # header; ours is added below, so drop the duplicate.
        payload = _SEPARATOR_RE.sub('', payload.lstrip(), count=1)

        # `class` decides how the solver reads the file (surfaceScalarField vs
        # volScalarField are not interchangeable), so it comes from the SOURCE.
        # `location` and `object` describe where the field now lives and must be
        # rewritten for the destination.
        dataClass = header.get('class', 'volScalarField')
        location = (Path(self._time) / self._rname).as_posix()
        self._text = (
            f'{_FOAM_BANNER}FoamFile\n'
            '{\n'
            f"    format      {header.get('format', 'ascii')};\n"
            f'    class       {dataClass};\n'
            f'    location    "{location}";\n'
            f'    object      {self._fieldName};\n'
            '}\n'
            '// * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * * //\n'
            f'{payload.lstrip()}'
        )
        return self

    def write(self):
        if self._text is None:
            return
        path = self.fullPath()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(self._text.encode('latin-1'))  # FA-A80-5: bytes as read
        logger.info("Imported field '%s' from %s", self._fieldName,
                    self.sourcePath())


def importedFieldWriters(db, rname: str, time: str) -> list:
    """ImportedField writers configured on this region, or []."""
    from foamflow.coredb.region_db import RegionDB
    xpath = RegionDB.getXPath(rname) + '/initialization/importedFields'
    if not db.exists(xpath):
        return []
    directory = (db.getValue(xpath + '/sourceDirectory') or '').strip()
    names = (db.getValue(xpath + '/fields') or '').split()
    if not directory or not names:
        return []
    return [ImportedField(rname, time, name, directory) for name in names]

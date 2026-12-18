# -*- coding: utf-8 -*-
"""STB-20: one check for project folders, used on create, open and save-as.

What breaks, and why (read from the code that hands paths to OpenFOAM):

- Spaces and quote characters. OpenFOAM keeps a case path as a ``fileName``,
  and ``fileName`` drops whitespace and the quote characters ``'`` and ``"``
  (``fileName::stripInvalid``). A case in ``D:\\My cases\\pipe`` is looked
  for in ``/mnt/d/Mycases/pipe`` and the run stops with "cannot find
  system/controlDict". A space is a warning only now: every OpenFOAM
  command reaches such a folder through a link without the space
  (``foamflow_core/case_link.py``). Quotes stay refused.
- Shell characters ``& ( ) ; | $ ` ! < > * ? [ ] { }``. Most commands are
  quoted before they reach ``bash -c`` (``environment_manager``), but some
  are not (``wsl_smoke_test_runner`` ``cd {wsl_case}``, the Linux terminal
  launch in ``foamflow_core/run.py``), and OpenFOAM expands ``$`` inside
  strings it reads (``$FOAM_CASE`` file entries).
- Network shares (``\\\\server\\share``). WSL reaches Windows drives as
  ``/mnt/<letter>``; ``to_posix_path`` passes a share through unchanged, so
  the solver cannot reach it. ``\\\\wsl$\\...`` paths are fine.
- Very long paths. Windows stops at 260 characters unless long paths are
  switched on, and a case adds its own levels below the project folder
  (``case/processor12/constant/polyMesh/sets/...``).
- Letters outside ASCII are passed through unchanged (wsl.exe gets a
  Unicode command line and /mnt is UTF-8), but OpenFOAM utilities and some
  log readers are byte-oriented and this was not proven safe; a warning only.
"""

from __future__ import annotations

import logging
import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path, PureWindowsPath
from typing import List, Optional, Union

ERROR = 'error'
WARNING = 'warning'
# Hosted-window handover item 3: a space is no longer blocking (foamflow_core/case_link.py).
SPACE_SEVERITY = WARNING

# The project folder may be at most this long, so that the deepest files the
# case writes below it stay under the 260-character Windows limit.
MAX_PROJECT_PATH_LENGTH = 160

_SHELL_CHARACTERS = set('&();|$`!<>*?[]{}')
_QUOTES = set('\'"')


@dataclass(frozen=True)
class PathIssue:
    severity: str   # ERROR blocks, WARNING is shown only
    part: str       # the folder name (or the whole path) that causes it
    message: str    # plain text for the user, names the part and what to do

    @property
    def blocking(self) -> bool:
        return self.severity == ERROR


def _parts(text: str) -> List[str]:
    return [p for p in re.split(r'[\\/]+', text) if p]


def _isUncShare(text: str) -> bool:
    normalized = text.replace('/', '\\')
    if not normalized.startswith('\\\\'):
        return False
    host = normalized[2:].split('\\', 1)[0].lower()
    return host not in ('wsl$', 'wsl.localhost', '?', '.')


def checkProjectPath(path: Union[str, Path, None]) -> List[PathIssue]:
    """Every problem with ``path`` as a project folder, worst first."""
    if path is None:
        return []
    text = str(path)
    if not text.strip():
        return []

    issues: List[PathIssue] = []

    if _isUncShare(text):
        issues.append(PathIssue(
            ERROR, str(PureWindowsPath(text).anchor or text),
            'The project is on a network share ({0}). OpenFOAM runs in WSL and '
            'cannot reach it. Choose a folder on a local drive.'.format(
                PureWindowsPath(text).anchor or text)))

    parts = _parts(text)
    if re.match(r'^[\\/]{2}(wsl\$|wsl\.localhost)[\\/]', text, re.IGNORECASE):
        parts = parts[2:]   # \\wsl$\<distro>\ maps to / inside WSL
    for part in parts:
        if re.fullmatch(r'[A-Za-z]:', part):
            continue
        if any(c.isspace() for c in part):
            issues.append(PathIssue(
                SPACE_SEVERITY, part,
                'The folder "{0}" contains a space. OpenFOAM cannot use paths '
                'with spaces, so FoamFlow runs it through a link without them '
                '(the case stays here). A name such as "{1}" avoids the link.'.format(
                    part, re.sub(r'\s+', '_', part.strip()))))
            # no continue: a space warns only, so the same folder's quotes and shell characters must still block
        bad =sorted({c for c in part if c in _QUOTES or c in _SHELL_CHARACTERS})
        if bad:
            issues.append(PathIssue(
                ERROR, part,
                'The folder "{0}" contains {1}. OpenFOAM cannot use these '
                'characters in a path. Use only letters, digits, "-", "_" and '
                '".".'.format(part, ' '.join(bad))))
            continue
        if any(ord(c) > 127 for c in part):
            issues.append(PathIssue(
                WARNING, part,
                'The folder "{0}" contains letters outside A-Z. Some OpenFOAM '
                'tools may not read it. A plain A-Z name is safer.'.format(part)))

    if len(text) > MAX_PROJECT_PATH_LENGTH:
        issues.append(PathIssue(
            ERROR, text,
            'The project path is {0} characters long; the limit is {1}, because '
            'the case adds its own folders below it and Windows stops at 260. '
            'Choose a shorter folder.'.format(len(text), MAX_PROJECT_PATH_LENGTH)))

    issues.sort(key=lambda i: 0 if i.blocking else 1)
    return issues


def projectPathError(path: Union[str, Path, None]) -> Optional[str]:
    """The first blocking problem as a message, or None when the path is usable."""
    for issue in checkProjectPath(path):
        if issue.blocking:
            return issue.message
    if path is not None and str(path).strip() and _isExistingFolder(path):
        return writeProbeError(path)   # A1-09: a folder being opened must take a write
    return None


logger = logging.getLogger(__name__)

WRITE_PROBE_PREFIX = '.foamflow-write-check-'


def writeProbeError(folder: Union[str, Path]) -> Optional[str]:
    """A1-09: an early warning when *folder* cannot take a new file, or None.

    It really writes: a uniquely named file is created in *folder*
    (tempfile.mkstemp, O_EXCL, so no existing file is ever opened), written
    and removed again. Permission flags (os.access) are not used; on Windows
    they miss ACLs and locks. A pass does not promise the later save works:
    that save still reports its own error."""
    folder = Path(folder)
    try:
        fd, name = tempfile.mkstemp(prefix=WRITE_PROBE_PREFIX, suffix='.tmp', dir=folder)
    except OSError as e:
        return _notWritable(folder, e)
    error = None
    try:
        try:
            os.write(fd, b'FoamFlow write check\n')
        finally:
            os.close(fd)
    except OSError as e:
        error = e
    finally:
        try:
            os.unlink(name)
        except OSError:
            logger.warning('Could not remove the write check file %s', name, exc_info=True)
    return _notWritable(folder, error) if error is not None else None


def _isExistingFolder(path) -> bool:
    """True for a folder that is there now. A path the system cannot even
    look at (a WSL share that is not running) is left to the real open."""
    try:
        return Path(path).is_dir()
    except OSError:
        return False


def _notWritable(folder: Path, e: OSError) -> str:
    reason = e.strerror or str(e) or type(e).__name__
    return ('FoamFlow cannot write to {0} ({1}). Check the permissions of the folder, '
            'or that it is not read-only or open in another program.'.format(folder, reason))

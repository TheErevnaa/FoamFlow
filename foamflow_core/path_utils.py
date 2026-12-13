# -*- coding: utf-8 -*-
"""Path translation utilities between Windows and WSL/POSIX environments."""

import platform
import re
from pathlib import Path


def to_posix_path(win_path: Path) -> str:
    """Convert Windows path to WSL-compatible POSIX path.

    Examples:
        D:\\Projects\\case  ->  /mnt/d/Projects/case
        \\\\wsl$\\Ubuntu\\home  ->  /home  (WSL network path)
    """
    s = str(win_path).replace('\\', '/')

    # UNC WSL path: \\wsl$\Distro\path or \\wsl.localhost\Distro\path
    unc_match = re.match(r'^//(?:wsl\$|wsl\.localhost)/[^/]+/(.*)', s)
    if unc_match:
        return '/' + unc_match.group(1)

    # Drive letter path: C:/path
    drive_match = re.match(r'^([A-Za-z]):/(.*)', s)
    if drive_match:
        drive = drive_match.group(1).lower()
        rest = drive_match.group(2)
        return f'/mnt/{drive}/{rest}'

    return s


def to_windows_path(posix_path: str) -> Path:
    """Convert WSL POSIX path back to Windows path.

    Examples:
        /mnt/d/Projects/case  ->  D:\\Projects\\case
    """
    m = re.match(r'^/mnt/([a-z])/(.*)', posix_path)
    if m:
        drive = m.group(1).upper()
        rest = m.group(2).replace('/', '\\')
        return Path(f'{drive}:\\{rest}')
    return Path(posix_path)


def needs_translation() -> bool:
    """Returns True if the current platform requires path translation."""
    return platform.system() == 'Windows'


# Aliases used in some plans/mocks
windows_to_wsl_path = to_posix_path
wsl_to_windows_path = to_windows_path

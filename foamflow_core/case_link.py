# -*- coding: utf-8 -*-
"""OpenFOAM in a folder whose path holds a space (hosted-window handover item 3).

OpenFOAM keeps a case path as a ``fileName``, and ``fileName`` drops white space and the quote characters
(``fileName::stripInvalid``): a case in ``/mnt/n/New folder/pipe`` is looked for in ``/mnt/n/Newfolder/pipe``.
``cwd()`` is ``getcwd()``, which always answers the physical path, so changing into a link is not enough.

So the command is given a path without those characters: for each folder of the path that holds one, a link in
the machine's ``/tmp/foamflow-case-links`` points at it, and every OpenFOAM program gets ``-case <link>/...``.
Paths in the arguments below the same folder are rewritten to the link as well. The case stays where it is: the
solver reads and writes the case folder itself through the link, and logs and process files are written in the
case folder as before. The shell still changes into the real folder (relative log and process files land
there); the OpenFOAM program itself starts in the link folder (``env -C``), because OpenFOAM also reads its
working folder (``getcwd`` answers the real path, with the space).

The link is made by the command itself (``mkdir -p`` and ``ln -sfn``), so it exists whenever the command runs,
even after the machine restarted. Its name is a hash of the folder it points at, so the same folder always has
the same link. Nothing is ever removed.
"""
from __future__ import annotations

import hashlib
import re
import shlex
from typing import Iterable, List, Optional, Tuple

LINK_ROOT = '/tmp/foamflow-case-links'

#: Characters OpenFOAM's fileName drops from a path.
_STRIPPED = re.compile(r'[\s\'"]')

#: Programs that are not OpenFOAM's: they get no ``-case``.
NOT_OPENFOAM = frozenset({'sh', 'bash', 'env', 'rm', 'cp', 'mv', 'ls', 'cat', 'mkdir', 'tar', 'test', 'true',
                          'false', 'echo', 'python', 'python3', 'find', 'du', 'df', 'stat', 'touch', 'ln',
                          'rsync', 'sha256sum', 'mpirun', 'setsid', 'stdbuf', 'timeout', 'nproc'})


def needsLink(posix_path: str) -> bool:
    """``posix_path`` holds a character OpenFOAM drops from a path."""
    return bool(posix_path) and bool(_STRIPPED.search(str(posix_path)))


def badPrefix(posix_path: str) -> Optional[str]:
    """The part of ``posix_path`` up to and including its last folder with such a character, or None."""
    text = str(posix_path)
    if not needsLink(text) or not text.startswith('/'):
        return None
    parts = text.split('/')
    last = max(i for i, part in enumerate(parts) if _STRIPPED.search(part))
    return '/'.join(parts[:last + 1])


def linkFor(prefix: str) -> str:
    """The link that stands for the folder ``prefix`` (always the same for the same folder)."""
    name = re.sub(r'[^A-Za-z0-9_-]+', '_', prefix.rstrip('/').rsplit('/', 1)[-1]).strip('_')[:24] or 'folder'
    return f'{LINK_ROOT}/{name}-{hashlib.sha256(prefix.encode("utf-8")).hexdigest()[:12]}'


def rewrite(posix_path: str, links: dict) -> str:
    """``posix_path`` with a linked folder replaced by its link (unchanged when none applies)."""
    text = str(posix_path)
    for prefix, link in links.items():
        if text == prefix or text.startswith(prefix + '/'):
            return link + text[len(prefix):]
    return text


def plan(case_posix: str, args: Iterable) -> Tuple[dict, str, List[str]]:
    """``(links, case, args)``: the links needed (folder -> link), the case path and the arguments as OpenFOAM
    gets them. ``links`` is empty when nothing needs one."""
    args = [str(a) for a in args]
    links = {}
    for value in [case_posix, *args]:
        prefix = badPrefix(value)
        if prefix is not None and prefix not in links:
            links[prefix] = linkFor(prefix)
    if not links:
        return {}, case_posix, args
    return links, rewrite(case_posix, links), [rewrite(a, links) for a in args]


def prelude(links: dict) -> str:
    """The shell text that makes the links (joined to the command with ``&&``)."""
    steps = [f'mkdir -p -- {shlex.quote(LINK_ROOT)}']
    steps += [f'ln -sfn -- {shlex.quote(target)} {shlex.quote(link)}' for target, link in links.items()]
    return ' && '.join(steps)


def isOpenFoamProgram(program) -> bool:
    name = str(program)
    return '/' not in name and name not in NOT_OPENFOAM


def withCase(args: List[str], case: str) -> List[str]:
    """``args`` with ``-case <case>`` added, unless they name a case already."""
    return list(args) if '-case' in args else [*args, '-case', case]


def command(args: List[str], case: str) -> List[str]:
    """The OpenFOAM program and its arguments as run: in the link folder, whose path has no space (OpenFOAM
    names its working folder in the job information, and ``getcwd`` answers the real folder), with ``-case``."""
    return ['env', '-C', LINK_ROOT, *withCase(args, case)]


__all__ = ['LINK_ROOT', 'needsLink', 'badPrefix', 'linkFor', 'rewrite', 'plan', 'prelude', 'isOpenFoamProgram',
           'withCase', 'command', 'NOT_OPENFOAM']

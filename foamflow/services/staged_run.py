# -*- coding: utf-8 -*-
"""Staged runs: the solver works in a folder inside the machine, the case keeps the results.

With ``run_location: staged`` a run copies the case into ``<staging_root>/<case id>`` inside the WSL machine
(or on the Linux computer itself), runs there, and copies the results back when the solver ends, when it is
stopped, when the project is opened again after FoamFlow was closed meanwhile, and when the person asks.

What stays in the case folder, so that everything that watches a run works as before:

* the solver's log files and the process files FoamFlow reads (pid, exit code);
* ``system`` and ``postProcessing``: the staged copy holds links to them. A stop request written to
  ``system/controlDict`` reaches the solver, and the monitors' data files grow where they always did.

Rules about the copy:

* the folder name is made here (project name and a random part), and the folder holds a file of our own with
  its id and its case. A folder without both is never written to or removed;
* results are compared after they were copied back (SHA-256 of every file). Only then is the copy removed. In
  every other case it is kept and the message names it;
* nothing in the case folder is ever deleted;
* values reach the shell as positional arguments, never as text of a script.
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import subprocess
import threading
from dataclasses import asdict, dataclass, replace
from pathlib import Path

from PySide6.QtCore import QObject, Signal

logger = logging.getLogger(__name__)

RECORD_FILE = '.foamflow_staged.json'
IN_PLACE, STAGED = 'in_place', 'staged'

_ID = re.compile(r'^[A-Za-z0-9][A-Za-z0-9_-]{0,60}-[0-9a-f]{10}$')
_lock = threading.RLock()      # one copy at a time: the end of a run and a request of the person may meet

# Where a staged copy must not end up once links are resolved (a pattern of `case`).
_MOUNTED_DRIVES = '/mnt/[a-zA-Z]/*'


class StagedRunError(RuntimeError):
    """A staged copy that could not be made, copied back or removed; the text says what is where."""


@dataclass(frozen=True)
class StagedCopy:
    """One staged copy, as the record in the case folder keeps it."""
    id: str
    case: str                  # the case folder as the machine sees it
    folder: str                # the staged copy inside the machine
    root: str
    mode: str                  # 'wsl' | 'native'
    distro: str = ''
    user: str = ''
    state: str = 'copying'     # 'copying' (nothing ran yet) | 'ready'
    made_post_processing: bool = False
    problem: str = ''          # why the last copy back failed

    @property
    def machine(self) -> str:
        return f'the WSL machine {self.distro}' if self.mode == 'wsl' and self.distro else 'this computer'

    @property
    def place(self) -> str:
        return f'{self.folder} in {self.machine}' if self.mode == 'wsl' else self.folder


class StagedRuns(QObject):
    """What happens to staged copies, for the window (connected to the facade's progress and the Run page)."""
    message = Signal(str)
    failed = Signal(str)
    changed = Signal()
    _instance = None

    @classmethod
    def instance(cls) -> 'StagedRuns':
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance


def _say(text: str, failed: bool = False) -> None:
    (logger.warning if failed else logger.info)(text)
    signals = StagedRuns.instance()
    signals.message.emit(text)
    if failed:
        signals.failed.emit(text)
    signals.changed.emit()


# --------------------------------------------------------------------------- the script inside the machine

# Every removal names its target as ${root:?}/${id:?}: the shell stops when one of them is empty.
_SCRIPT = r'''
main() {
set -u -o pipefail
export LC_ALL=C.UTF-8
fail() { printf 'FF_ERROR=%s\n' "$1"; exit 3; }
action=$1; root=$2; id=$3; orig=$4; case_of_copy=$5; running=$6; made=$7
[ -n "$root" ] && [ -n "$id" ] && [ -n "$orig" ] || fail "the staging folder, the id and the case folder are needed"
dest=$root/$id
mark=$dest/.foamflow_staged
stamp=$dest/.foamflow_staged.start

if [ "$action" = in ]; then
    [ -d "$orig" ] || fail "the case folder $orig cannot be seen from there"
    mkdir -p -- "$root" 2>/dev/null && [ -w "$root" ] || fail "the folder $root cannot be written by the user $(id -un)"
    root=$(cd -P -- "$root" && pwd -P) && [ -n "$root" ] || fail "the staging folder cannot be opened"
    case $root/ in /|@MOUNTED@) fail "the folder $root is on a mounted Windows drive";; esac
    dest=$root/$id; mark=$dest/.foamflow_staged; stamp=$dest/.foamflow_staged.start
    need=$(du -skL --exclude=postProcessing -- "$orig" 2>/dev/null | cut -f1)
    free=$(df -Pk -- "$root" | awk 'NR==2 {print $4}')
    if [ "${free:-0}" -lt $(( ${need:-0} + ${need:-0} / 5 + 102400 )) ]; then
        fail "the case needs about $(( ${need:-0} / 1024 )) MB and $root has $(( ${free:-0} / 1024 )) MB free"
    fi
    mkdir -- "$dest" || fail "the folder $dest could not be made"
    undo() { rm -rf --one-file-system -- "${root:?}/${id:?}"; fail "$1"; }
    printf '%s\n%s\n' "$id" "$orig" > "$mark" || undo "the folder $dest cannot be written"
    cd -- "$orig" || undo "the case folder $orig cannot be opened"
    shopt -s dotglob nullglob
    for entry in *; do
        case $entry in
            system|postProcessing|stdout.log|stderr.log|.foamflow_solver.*|.foamflow_staged*) continue;;
        esac
        cp -RL -- "./$entry" "$dest/" || undo "$entry could not be copied"
    done
    made=0
    if [ ! -d postProcessing ]; then mkdir postProcessing && made=1 || undo "postProcessing could not be made in the case"; fi
    ln -s -- "$orig/system" "$dest/system" && ln -s -- "$orig/postProcessing" "$dest/postProcessing" \
        || undo "the links to the case could not be made"
    : > "$stamp"
    printf 'FF_FOLDER=%s\nFF_ROOT=%s\nFF_DISTRO=%s\nFF_MADE=%s\n' "$dest" "$root" "${WSL_DISTRO_NAME:-}" "$made"
    exit 0
fi

[ -d "$dest" ] || fail "the folder $dest is not there any more"
[ "$(cd -P -- "$dest" && pwd -P)" = "$dest" ] || fail "$dest is a link to another folder"
{ read -r mark_id; read -r mark_case; } < "$mark" 2>/dev/null || fail "$dest has no mark of FoamFlow"
[ "$mark_id" = "$id" ] && [ "$mark_case" = "$case_of_copy" ] || fail "$dest belongs to another case"
[ -d "$orig" ] || fail "the case folder $orig cannot be seen from there"

in_use() {
    for link in /proc/[0-9]*/cwd; do
        where=$(readlink -- "$link" 2>/dev/null) || continue
        case $where/ in "$dest"/*) return 0;; esac
    done
    return 1
}
remove() {                                     # the links first, so that nothing behind them can be reached
    rm -f -- "${root:?}/${id:?}/system" "${root:?}/${id:?}/postProcessing"
    [ -L "$dest/system" ] || [ -L "$dest/postProcessing" ] || rm -rf --one-file-system -- "${root:?}/${id:?}"
    [ "$made" = 1 ] && rmdir -- "$orig/postProcessing" 2>/dev/null
    [ -e "$dest" ] && printf 'FF_LEFT=1\n'
    return 0
}

if [ "$running" = 0 ]; then
    waited=0
    while in_use; do
        [ "$waited" -ge 20 ] && fail "a process still works in $dest"
        sleep 1; waited=$(( waited + 1 ))
    done
fi
if [ ! -e "$stamp" ]; then                     # the copying was interrupted: no solver ever ran there
    [ "$running" = 0 ] && remove
    printf 'FF_COPIED=0\n'; exit 0
fi

cd -- "$dest" || fail "$dest cannot be opened"
list=$dest/.foamflow_staged.list; sums=$dest/.foamflow_staged.sums
skip=()
if [ "$running" = 1 ]; then                    # a time folder the solver writes at this moment is left for later
    just=@$(( $(date +%s) - 5 ))
    while IFS= read -r -d '' folder; do
        [[ ${folder##*/} =~ ^[0-9]+(\.[0-9]+)?([eE][-+]?[0-9]+)?$ ]] || continue
        if [ -n "$(find "$folder" -type f -newermt "$just" -print -quit)" ]; then
            skip+=( -o -path "$folder" ); printf 'FF_SKIPPED=%s\n' "${folder#./}"
        fi
    done < <(find . -mindepth 1 -maxdepth 2 -type d \( -path './[0-9]*' -o -path './processor*/[0-9]*' \) -print0)
fi
find . \( -path ./system -o -path ./postProcessing -o -path ./dynamicCode -o -path './.foamflow_staged*' \
    ${skip[@]+"${skip[@]}"} \) -prune -o -xtype f -cnewer "$stamp" -print0 > "$list" \
    || fail "the results in $dest could not be listed"
count=$(tr -cd '\0' < "$list" | wc -c)
if [ "$count" -gt 0 ]; then
    xargs -0 -a "$list" sha256sum -- > "$sums" || fail "the results in $dest could not be read"
    # cp and not tar: a mounted drive refuses the mode and the time of a file that belongs to somebody else
    xargs -0 -a "$list" cp --parents -L -t "$orig" --         || fail "the results could not be written to the case folder"
    if ! ( cd -- "$orig" && sha256sum -c --status -- "$sums" ); then
        [ "$running" = 1 ] && printf 'FF_SKIPPED=%s\n' 'files that changed while they were copied' \
            || fail "the files in the case folder are not the same as the results"
    fi
fi
printf 'FF_COPIED=%s\n' "$count"
[ "$running" = 1 ] || remove
exit 0
}
main "$@" < /dev/null
'''


def _shell(copy: StagedCopy) -> list:
    if copy.mode != 'wsl':
        return ['bash']
    command = ['wsl.exe']
    if copy.distro:
        command += ['-d', copy.distro]
    if copy.user:
        command += ['-u', copy.user]
    return command + ['-e', 'bash']


def _machineRun(copy: StagedCopy, action: str, orig: str, running: bool = False) -> dict:
    """Run the script for ``copy``; its ``FF_`` lines as a dict (``skipped`` a list)."""
    import platform
    options = {}
    if platform.system() == 'Windows':
        options['creationflags'] = subprocess.CREATE_NO_WINDOW
    command = [*_shell(copy), '-s', '--', action, copy.root, copy.id, orig, copy.case,
               '1' if running else '0', '1' if copy.made_post_processing else '0']
    script = _SCRIPT.replace('@MOUNTED@', _MOUNTED_DRIVES).replace('\r\n', '\n')
    try:
        done = subprocess.run(command, input=script.encode('utf-8'), capture_output=True, **no_window_kwargs(options.pop('creationflags', 0)), **options)
    except OSError as e:
        raise StagedRunError(f'the machine could not be reached: {e}') from e
    answer = {'skipped': []}
    for line in done.stdout.decode('utf-8', 'replace').splitlines():
        key, sep, value = line.partition('=')
        if not sep or not key.startswith('FF_'):
            continue
        if key == 'FF_SKIPPED':
            answer['skipped'].append(value)
        else:
            answer[key[3:].lower()] = value
    if done.returncode != 0:
        detail = ' '.join(done.stderr.replace(b'\0', b'').decode('utf-8', 'replace').split()[-60:])
        reason = answer.get('error') or 'the machine gave no answer'
        raise StagedRunError(f'{reason} ({detail})' if detail else reason)
    return answer


# --------------------------------------------------------------------------- the record in the case folder

def _seenFrom(mode: str, casePath: Path) -> str:
    from foamflow_core.environment_manager import to_posix_path
    return to_posix_path(Path(casePath)) if mode == 'wsl' else Path(casePath).as_posix()


def _write(casePath: Path, copy: StagedCopy) -> None:
    target = Path(casePath) / RECORD_FILE
    part = target.with_name(RECORD_FILE + '.part')
    part.write_text(json.dumps(asdict(copy), indent=2), encoding='utf-8')
    part.replace(target)


def _usable(data) -> StagedCopy | None:
    """The record as a StagedCopy when every value is one this module could have written."""
    from foamflow.coredb import host_environment
    if not isinstance(data, dict) or set(data) - set(StagedCopy.__dataclass_fields__):
        return None
    try:
        copy = StagedCopy(**data)
    except TypeError:
        return None
    texts = (copy.id, copy.case, copy.folder, copy.root, copy.mode, copy.distro, copy.user, copy.state, copy.problem)
    if not all(isinstance(v, str) for v in texts) or not isinstance(copy.made_post_processing, bool):
        return None
    if not _ID.match(copy.id) or copy.mode not in ('wsl', 'native') or host_environment.pathProblem(copy.root) \
            or len(copy.root.strip('/').split('/')) < 2 or copy.folder != f'{copy.root}/{copy.id}' or not copy.case.startswith('/'):
        return None
    if copy.distro and host_environment.distroProblem(copy.distro) or copy.user and host_environment.userProblem(copy.user):
        return None
    return copy


def record(casePath) -> StagedCopy | None:
    """The staged copy whose results this case still waits for, or None.

    A case folder that was duplicated (Save As) carries a copy of the record: as long as the folder the record
    names exists, the staged copy belongs to that one."""
    if casePath is None:
        return None
    path = Path(casePath) / RECORD_FILE
    try:
        if not path.is_file():
            return None
        copy = _usable(json.loads(path.read_text(encoding='utf-8')))
    except (OSError, ValueError):
        copy = None
    if copy is None:
        logger.warning('%s is not a record of a staged run; it is not used', path)
        return None
    if copy.case != _seenFrom(copy.mode, casePath) and _hostFolder(copy).is_dir():
        return None
    return copy


def _hostFolder(copy: StagedCopy) -> Path:
    drive = re.match(r'^/mnt/([a-zA-Z])/(.*)$', copy.case) if copy.mode == 'wsl' else None
    return Path(f'{drive.group(1)}:/{drive.group(2)}') if drive else Path(copy.case)


def _forget(casePath: Path) -> None:
    try:
        (Path(casePath) / RECORD_FILE).unlink(missing_ok=True)
    except OSError:
        logger.warning('Could not remove %s', Path(casePath) / RECORD_FILE, exc_info=True)


def _caseId(casePath: Path) -> str:
    name = Path(casePath).name
    if name.lower() == 'case':                     # every project's live case folder has the same name
        name = Path(casePath).parent.name
    name = re.sub(r'[^A-Za-z0-9_-]+', '_', name).strip('_-')[:40] or 'case'
    return f'{name}-{secrets.token_hex(5)}'


# --------------------------------------------------------------------------- copy in, copy back, leave

def wanted() -> bool:
    """Whether runs take place in the staging folder."""
    from foamflow.coredb.app_settings import AppSettings
    return AppSettings.getRunLocation() == STAGED


def stageIn(casePath) -> StagedCopy:
    """Copy the case into the machine and record the copy in the case folder."""
    from foamflow.coredb import host_environment
    from foamflow.coredb.app_settings import AppSettings
    from foamflow_core.environment_manager import EnvironmentManager, NativeExecutor, WSLExecutor
    casePath = Path(casePath)
    root = AppSettings.getStagingRoot()
    problem = host_environment.stagingRootProblem(root) if root else (
        'is not set (Settings > Solver Environment > Runs, for example /home/foamuser/runs)')
    if problem:
        raise StagedRunError(f'The staging folder {problem}')
    executor = EnvironmentManager.instance().get_executor()
    if isinstance(executor, WSLExecutor):
        mode, distro, user = 'wsl', executor._config.wsl_distro, executor._config.wsl_user
    elif isinstance(executor, NativeExecutor):
        mode, distro, user = 'native', '', ''
    else:
        raise StagedRunError('A staged run needs WSL or a Linux installation; in a container the case runs in place.')
    with _lock:
        if (held := record(casePath)) is not None:
            raise StagedRunError(pendingText(held))
        name = _caseId(casePath)
        copy = StagedCopy(id=name, case=_seenFrom(mode, casePath), folder=f'{root}/{name}', root=root, mode=mode,
                          distro=distro or '', user=user or '')
        _say(f'Copying the case to {copy.place}...')
        _write(casePath, copy)
        try:
            answer = _machineRun(copy, 'in', copy.case)
        except StagedRunError as e:
            _forget(casePath)          # the script removed what it had copied; the case itself was only read
            raise StagedRunError(f'The case could not be copied to {copy.place}: {e}') from e
        copy = replace(copy, state='ready', folder=answer.get('folder', copy.folder), root=answer.get('root', root),
                       distro=copy.distro or answer.get('distro', ''), made_post_processing=answer.get('made') == '1')
        _write(casePath, copy)
    _say(f'The solver runs in {copy.place}. Results are copied back when it ends.')
    return copy


def copyBack(casePath, running: bool = False) -> dict:
    """Copy the results of the staged run into the case folder.

    ``running``: the solver still works there; finished time folders are copied and the staged copy stays.
    Otherwise the copy is removed once every file was compared. ``{copied, skipped, removed, folder, message}``;
    ``{}`` when the case waits for no staged copy. A failure keeps the copy and raises with its place."""
    casePath = Path(casePath)
    with _lock:
        copy = record(casePath)
        if copy is None:
            return {}
        try:
            answer = _machineRun(copy, 'back', _seenFrom(copy.mode, casePath), running)
        except StagedRunError as e:
            if copy.state == 'copying':            # FoamFlow ended while it copied the case: nothing ran there
                _forget(casePath)
                _say(f'An unfinished copy of the case may be left in {copy.place}; no solver ran there.')
                return {}
            _write(casePath, replace(copy, problem=str(e)))
            raise StagedRunError(failedText(copy, str(e))) from e
        copied = int(answer.get('copied') or 0)
        if running:
            later = f" Not yet: {', '.join(answer['skipped'])}." if answer['skipped'] else ''
            text = f'{copied} file(s) copied back from {copy.place}; the run goes on there.{later}'
        else:
            _forget(casePath)
            text = f'Results copied back from {copy.place} ({copied} file(s)).'
            text += (' The copy there could not be removed completely.' if answer.get('left')
                     else ' The copy there was removed.')
    _say(text)
    return {'copied': copied, 'skipped': answer['skipped'], 'removed': not running and not answer.get('left'),
            'folder': copy.folder, 'message': text}


def finish(casePath) -> str:
    """The copy back at the end of a run; the text of a failure (shown to the person), else ''."""
    try:
        copyBack(casePath)
    except StagedRunError as e:
        _say(str(e), failed=True)
        return str(e)
    return ''


def release(casePath) -> str:
    """Stop waiting for the staged copy: it stays where it is, and the case can be run again. Its place."""
    with _lock:
        copy = record(casePath)
        if copy is None:
            return ''
        _forget(casePath)
    _say(f'The results in {copy.place} were left there. FoamFlow does not look after that folder any more.')
    return copy.place


def failedText(copy: StagedCopy, reason: str) -> str:
    return (f'The results of this run are not in the case folder yet. They are in {copy.place} and were kept: '
            f'{reason}. Use Copy Results Back on the Run page to try again.')


def pendingText(copy: StagedCopy) -> str:
    return (f'The results of an earlier run are still in {copy.place}'
            f'{": " + copy.problem if copy.problem else ""}. Copy them back first (Copy Results Back on the Run '
            f'page, run.staged.copy_back), or leave them there (Leave Them There, run.staged.release).')


# --------------------------------------------------------------------------- starting a solver

def launchSolver(solver, casePath: Path, uuid, parallel, log_header: str = ''):
    """``foamflow_core.run.launchSolver``, in the staging folder when runs are staged."""
    from foamflow_core import run
    from foamflow_core.environment_manager import workingFolder
    if not wanted():
        return run.launchSolver(solver, casePath, uuid, parallel, log_header=log_header)
    copy = stageIn(casePath)
    try:
        with workingFolder(copy.folder):
            started = run.launchSolver(solver, casePath, uuid, parallel, log_header=log_header)
    except BaseException:
        finish(casePath)
        raise
    if not started:
        finish(casePath)
    return started


class _StagedProcess:
    """The asyncio process of a staged batch case: ``wait`` ends when the results are back."""

    def __init__(self, process, casePath):
        self._process, self._casePath = process, casePath

    def __getattr__(self, name):
        return getattr(self._process, name)

    async def wait(self):
        import asyncio
        code = await self._process.wait()
        if problem := await asyncio.to_thread(finish, self._casePath):
            raise StagedRunError(problem)
        return code


async def runBatchSolver(program, *args, parallel, cwd: Path = None, **streams):
    """``foamflow_core.run.runParallelUtility`` for a batch case, in the staging folder when runs are staged."""
    import asyncio
    from foamflow_core import run
    from foamflow_core.environment_manager import workingFolder
    if not wanted():
        return await run.runParallelUtility(program, *args, parallel=parallel, cwd=cwd, **streams)
    copy = await asyncio.to_thread(stageIn, cwd)
    try:
        with workingFolder(copy.folder):
            process = await run.runParallelUtility(program, *args, parallel=parallel, cwd=cwd, **streams)
    except BaseException:
        await asyncio.to_thread(finish, cwd)
        raise
    return _StagedProcess(process, cwd)

# No console window for background child processes (FoamFlow.exe is a windowed build).
# Imported at the end so the lines cited in planning/DEFECT_REGISTER.md do not move;
# the name is looked up when a launch runs.
from foamflow_core.no_window import no_window_kwargs  # noqa: E402

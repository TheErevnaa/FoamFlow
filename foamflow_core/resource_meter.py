# -*- coding: utf-8 -*-
"""CPU and memory of the place the solver runs in (the title-bar meters,
ported from FoamMesh's ``support/resource_meter.py``, 2026-12-19).

One source at a time, the one Settings > Solver Environment names
(``AppSettings.getV13ExecMode``, as ``EnvironmentManager`` reads it):

* **WSL, while FoamFlow runs a job in it** (the solver, decomposePar,
  redistribute, a mesh step: any ``wsl.exe`` child of this FoamFlow, or the
  case manager's RUNNING state): read from inside (``/proc/stat`` and
  ``/proc/meminfo``) by one hidden child that answers every two seconds and
  ends with the run, or with FoamFlow.
* **WSL, at every other time**: read from Windows, off the ``vmmemWSL``
  (or ``vmmem``) process. A ``wsl.exe`` call would boot a stopped WSL and
  would keep an idle one from ever shutting itself down, so none is made.
  WSL keeps memory it has freed, so this RAM figure stands above the one
  read inside.
* **This computer** (native or container mode, or not Windows): the whole
  machine, through psutil.

Every child this module starts hides its console window. Nothing here
imports Qt. :meth:`ResourceMeter.read` takes some milliseconds and is called
on a worker thread.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import logging
import os
import re
import subprocess
import threading
import time

from foamflow_core.no_window import no_window_kwargs

logger = logging.getLogger(__name__)

#: How often the inside reader answers, and the meters ask.
INTERVAL_SECONDS = 2.0
#: An inside reading older than this is no longer the present.
INSIDE_FRESH_SECONDS = 3 * INTERVAL_SECONDS
#: RAM is short (the meter turns amber) when less than this share is free.
FREE_SHORT_PERCENT = 10.0
_VM_PROCESSES = ('vmmemwsl', 'vmmem')
GIB = 1024 ** 3
MIB = 1024 ** 2

#: Ends when its input closes (FoamFlow let it go, or is gone): ``read`` then
#: answers 1 at once, and more than 128 when only the two seconds ran out.
INSIDE_SCRIPT = (
    'while :; do read -r line < /proc/stat; echo "$line"; '
    'while read -r key value unit; do case $key in '
    'MemTotal:|MemAvailable:) echo "$key $value";; esac; '
    'done < /proc/meminfo; echo "cores $(nproc)"; echo end; '
    'read -r -t 2 stop; [ $? -gt 128 ] || exit 0; done')


@dataclass(frozen=True)
class Reading:
    """``source`` is ``wsl``, ``wsl_off`` or ``computer``; ``inside`` is True
    when WSL answered itself. A percentage that cannot be told yet (the first
    reading has no interval behind it) is None."""

    source: str
    cpu: float | None = None
    ram: float | None = None
    ram_used: int = 0
    ram_total: int = 0
    cores: int = 0
    inside: bool = False
    distribution: str = ''
    #: FoamFlow's own memory, and what this computer has free.
    process: int = 0
    free: int = 0
    #: Less than FREE_SHORT_PERCENT of the RAM is free (this computer's, or
    #: the measured place's).
    short: bool = False
    #: A FoamFlow job runs now.
    running: bool = False

    def to_dict(self) -> dict:
        return asdict(self)


def _percent(part: float, whole: float) -> float | None:
    if whole <= 0:
        return None
    return max(0.0, min(100.0, 100.0 * part / whole))


def parse_inside(lines) -> dict | None:
    """``{busy, total, ram_total, ram_available, cores}`` of one answer."""
    found: dict[str, int] = {}
    for line in lines:
        words = line.split()
        if not words:
            continue
        try:
            if words[0] == 'cpu':
                # user nice system idle iowait irq softirq steal; guest time
                # is already in user.
                ticks = [int(word) for word in words[1:9]]
                found['total'] = sum(ticks)
                found['busy'] = sum(ticks) - ticks[3] - ticks[4]
            elif words[0] == 'MemTotal:':
                found['ram_total'] = int(words[1]) * 1024
            elif words[0] == 'MemAvailable:':
                found['ram_available'] = int(words[1]) * 1024
            elif words[0] == 'cores':
                found['cores'] = int(words[1])
        except (IndexError, ValueError):
            return None
    return found if {'total', 'ram_total', 'ram_available'} <= set(found) \
        else None


class InsideReader:
    """The hidden child that reads WSL from inside while a run goes."""

    def __init__(self, distribution: str, user: str, popen=None):
        argv = ['wsl.exe']
        if distribution:
            argv += ['--distribution', distribution]
        if user:
            argv += ['--user', user]
        argv += ['--exec', 'bash', '-c', INSIDE_SCRIPT]
        self._latest: tuple[float, dict] | None = None
        self._before: dict | None = None
        self._cpu: float | None = None
        self._child = (popen or subprocess.Popen)(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, text=True, encoding='utf-8',
            errors='replace', **no_window_kwargs())
        self._thread = threading.Thread(
            target=self._follow, name='foamflow-wsl-meter', daemon=True)
        self._thread.start()

    @property
    def pid(self) -> int | None:
        return getattr(self._child, 'pid', None)

    def _follow(self) -> None:
        held: list[str] = []
        try:
            for line in self._child.stdout:
                if line.strip() != 'end':
                    held.append(line)
                    continue
                answer, held = parse_inside(held), []
                if answer is None:
                    continue
                before, self._before = self._before, answer
                if before is not None:
                    self._cpu = _percent(answer['busy'] - before['busy'],
                                         answer['total'] - before['total'])
                self._latest = (time.monotonic(), answer)
        except (OSError, ValueError):                       # closed under it
            logger.debug('WSL meter ended', exc_info=True)

    def reading(self) -> tuple[float, dict] | None:
        """``(cpu percent, answer)`` while fresh; None before the second
        answer and when the child has gone quiet."""
        latest = self._latest
        if (latest is None or self._cpu is None
                or time.monotonic() - latest[0] > INSIDE_FRESH_SECONDS):
            return None
        return self._cpu, latest[1]

    def stop(self) -> None:
        """Close the child's input, which ends it at both ends; the Windows
        half is stopped as well if it has not gone in a moment."""
        child = self._child

        def finish():
            try:
                child.stdin.close()
            except (OSError, ValueError, AttributeError):
                pass
            try:
                child.wait(timeout=5)
            except subprocess.TimeoutExpired:
                child.kill()
        threading.Thread(target=finish, name='foamflow-wsl-meter-end',
                         daemon=True).start()


def vm_process() -> tuple[float, int] | None:
    """``(CPU seconds used so far, working set)`` of the WSL VM's process, or
    None when there is none. Windows only, no administrator rights.

    One ``NtQuerySystemInformation`` snapshot through ctypes (FoamMesh's
    measured choice): walking every process with psutil opens each one for
    its name and takes 100 to 270 ms at a time.
    """
    if os.name != 'nt':
        return None
    import ctypes
    import struct
    size = 1 << 20
    query = ctypes.windll.ntdll.NtQuerySystemInformation
    status = 0
    for _ in range(6):
        buffer = ctypes.create_string_buffer(size)
        needed = ctypes.c_ulong(0)
        status = query(5, buffer, size, ctypes.byref(needed)) & 0xFFFFFFFF
        if status != 0xC0000004:                # STATUS_INFO_LENGTH_MISMATCH
            break
        size = max(size * 2, needed.value + (1 << 16))
    if status != 0:
        return None
    base, offset, found = ctypes.addressof(buffer), 0, {}
    while True:
        step, = struct.unpack_from('<I', buffer, offset)
        length, = struct.unpack_from('<H', buffer, offset + 56)
        address, = struct.unpack_from('<Q', buffer, offset + 64)
        if length and base <= address < base + size:
            start = address - base
            name = buffer[start:start + length].decode('utf-16-le', 'replace')
            name = name.lower().removesuffix('.exe')
            if name in _VM_PROCESSES:
                user, kernel = struct.unpack_from('<qq', buffer, offset + 40)
                working, = struct.unpack_from('<Q', buffer, offset + 144)
                found[name] = ((user + kernel) / 1e7, int(working))
        if not step:
            break
        offset += step
    return next((found[name] for name in _VM_PROCESSES if name in found), None)


_SIZE_UNITS = (('TIB', 1024 ** 4), ('GIB', GIB), ('MIB', MIB), ('KIB', 1024),
               ('TB', 1024 ** 4), ('GB', GIB), ('MB', MIB), ('KB', 1024),
               ('T', 1024 ** 4), ('G', GIB), ('M', MIB), ('K', 1024),
               ('B', 1))


def _wslconfig_text() -> str | None:
    path = os.path.join(os.environ.get('USERPROFILE')
                        or os.path.expanduser('~'), '.wslconfig')
    try:
        with open(path, encoding='utf-8', errors='replace') as handle:
            return handle.read()
    except OSError:
        return None


def _wslconfig_value(text: str | None, wanted: str) -> str | None:
    """The raw value of *wanted* in the ``[wsl2]`` section."""
    section = ''
    for line in str(text or '').splitlines():
        line = re.split('[#;]', line, maxsplit=1)[0].strip()
        if not line:
            continue
        if line.startswith('['):
            section = line.strip('[]').strip().lower()
            continue
        key, separator, value = line.partition('=')
        if section == 'wsl2' and separator and key.strip().lower() == wanted:
            return value.strip()
    return None


def wslconfig_processors(text: str | None = None) -> int | None:
    """``processors=`` in the ``[wsl2]`` section of ``.wslconfig``."""
    value = _wslconfig_value(_wslconfig_text() if text is None else text,
                             'processors')
    if value is None:
        return None
    try:
        return max(1, int(value))
    except ValueError:
        return None


def wslconfig_memory(text: str | None = None) -> int | None:
    """Bytes of ``memory=`` in the ``[wsl2]`` section of ``.wslconfig``."""
    value = _wslconfig_value(_wslconfig_text() if text is None else text,
                             'memory')
    if value is None:
        return None
    value = value.strip('"').replace(' ', '').upper()
    scale = 1
    for suffix, factor in _SIZE_UNITS:
        if value.endswith(suffix):
            value, scale = value[:-len(suffix)], factor
            break
    try:
        return int(float(value) * scale) or None
    except ValueError:
        return None


def wsl_share() -> tuple[int, int]:
    """``(cores, bytes)`` WSL is given: ``.wslconfig``, else WSL's own
    default (every core, half the RAM)."""
    import psutil
    text = _wslconfig_text()
    cores = wslconfig_processors(text) or os.cpu_count() or 1
    memory = wslconfig_memory(text) or int(psutil.virtual_memory().total) // 2
    return cores, memory


@dataclass(frozen=True)
class Environment:
    """Where the solver runs: ``kind`` is ``wsl`` or ``native``."""

    kind: str
    distribution: str = ''
    user: str = ''


def solver_environment() -> Environment:
    """Settings > Solver Environment, as ``EnvironmentManager`` reads it."""
    from foamflow.coredb.app_settings import AppSettings
    mode = AppSettings.getV13ExecMode()
    if mode != 'wsl' or os.name != 'nt':
        return Environment('native')
    return Environment('wsl', AppSettings.getV13WslDistro() or '',
                       AppSettings.getV13WslUser() or '')


def wsl_jobs_running(exclude=()) -> bool:
    """A ``wsl.exe`` child of this FoamFlow runs now (the solver,
    decomposePar, a mesh step, a probe); the meter's own reader (*exclude*)
    and its children do not count. Reads only this process's children."""
    import psutil
    try:
        children = psutil.Process().children(recursive=True)
    except psutil.Error:
        return False
    skipped = {pid for pid in exclude if pid}
    for child in children:
        if child.pid in skipped:
            continue
        try:
            if child.name().lower() not in ('wsl.exe', 'wsl'):
                continue
            parents = {parent.pid for parent in child.parents()}
        except psutil.Error:
            continue
        if parents & skipped:
            continue
        return True
    return False


class ResourceMeter:
    """Takes the readings; holds what one needs from the one before."""

    def __init__(self, *, environment=None, vm=None, share=None, inside=None,
                 jobs=None, machine=None, computer=None):
        self._environment = environment or solver_environment
        self._vm = vm or vm_process
        self._share = share or wsl_share
        self._newInside = inside or InsideReader
        self._jobs = jobs or wsl_jobs_running
        self._machineOf = machine or self._machine
        self._computerOf = computer or self._computer
        self._inside = None
        self._insideOf: tuple | None = None
        #: Readers let go but perhaps not ended yet: not FoamFlow jobs.
        self._letGo: set[int] = set()
        self._lastVm: tuple[float, float] | None = None
        self._lock = threading.Lock()

    def read(self, running: bool = False) -> Reading:
        """One reading. *running*: the case manager says a run goes now; a
        ``wsl.exe`` child of FoamFlow counts as a run as well."""
        with self._lock:
            environment = self._environment()
            machine = self._machineOf()
            if environment.kind != 'wsl':
                self._letInsideGo()
                return self._computerOf(machine)
            if not running:
                self._pruneLetGo()
                own = {getattr(self._inside, 'pid', None), *self._letGo}
                try:
                    running = bool(self._jobs(tuple(own)))
                except Exception:                           # noqa: BLE001
                    logger.debug('FoamFlow jobs not read', exc_info=True)
            self._followRun(running, environment)
            return self._wsl(environment.distribution, machine, running)

    def close(self) -> None:
        """Let WSL go; the next reading takes it up again if a run goes.
        Never waits: a reading under way holds the lock."""
        if self._inside is None and self._insideOf is None:
            return

        def work():
            with self._lock:
                self._letInsideGo()
        threading.Thread(target=work, name='foamflow-resource-meter-close',
                         daemon=True).start()

    # -- the parts ---------------------------------------------------------- #

    @staticmethod
    def _machine() -> dict:
        import psutil
        memory = psutil.virtual_memory()
        free = int(memory.available)
        return {'process': int(psutil.Process().memory_info().rss),
                'free': free,
                'short': _percent(free, memory.total) is not None
                and _percent(free, memory.total) < FREE_SHORT_PERCENT}

    @staticmethod
    def _computer(machine: dict) -> Reading:
        import psutil
        memory = psutil.virtual_memory()
        used = int(memory.total) - int(memory.available)
        return Reading('computer', float(psutil.cpu_percent(interval=None)),
                       _percent(used, memory.total), used, int(memory.total),
                       os.cpu_count() or 1, **machine)

    def _followRun(self, running: bool, environment) -> None:
        wanted = ((environment.distribution, environment.user)
                  if running else None)
        if wanted == self._insideOf:
            return
        self._letInsideGo()
        self._insideOf = wanted
        if wanted is not None:
            try:
                self._inside = self._newInside(*wanted)
            except OSError:
                logger.debug('no inside WSL reading', exc_info=True)

    def _letInsideGo(self) -> None:
        inside, self._inside, self._insideOf = self._inside, None, None
        if inside is not None:
            pid = getattr(inside, 'pid', None)
            if pid:
                self._letGo.add(pid)
            inside.stop()

    def _pruneLetGo(self) -> None:
        if self._letGo:
            try:
                import psutil
                self._letGo = {pid for pid in self._letGo
                               if psutil.pid_exists(pid)}
            except Exception:                               # noqa: BLE001
                pass

    @staticmethod
    def _short(machine: dict, ram: float | None) -> dict:
        """The machine's figures, short also when the measured place has
        less than FREE_SHORT_PERCENT free."""
        short = bool(machine.get('short')) or (
            ram is not None and 100.0 - ram < FREE_SHORT_PERCENT)
        return {**machine, 'short': short}

    def _wsl(self, distribution: str, machine: dict, running: bool) -> Reading:
        now, vm = time.monotonic(), self._vm()
        last, self._lastVm = self._lastVm, None if vm is None else (now, vm[0])
        told = self._inside.reading() if self._inside is not None else None
        if told is not None:
            cpu, answer = told
            used = answer['ram_total'] - answer['ram_available']
            ram = _percent(used, answer['ram_total'])
            return Reading('wsl', cpu, ram, used, answer['ram_total'],
                           answer.get('cores') or 0, True, distribution,
                           running=running, **self._short(machine, ram))
        if vm is None:
            return Reading('wsl_off', distribution=distribution,
                           running=running, **machine)
        cores, memory = self._share()
        cpu = None
        if last is not None and now > last[0] and vm[0] >= last[1]:
            cpu = _percent(vm[0] - last[1], (now - last[0]) * cores)
        ram = _percent(vm[1], memory)
        return Reading('wsl', cpu, ram, vm[1], memory, cores, False,
                       distribution, running=running,
                       **self._short(machine, ram))

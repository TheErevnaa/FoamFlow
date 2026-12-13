#!/usr/bin/env python
# -*- coding: utf-8 -*-

"""Crash-safe file writes and a free-space precheck (GH S2: STB-12, STB-19).

atomic_write_text writes to a temp file in the same folder, flushes it to
disk and swaps it in with os.replace, so a reader sees either the old file or
the new one, never a half-written one.
"""

import contextlib
import logging
import os
import shutil
import tempfile
import time
from pathlib import Path

import yaml

logger = logging.getLogger(__name__)

# Windows: an antivirus scanner or the search indexer can hold a freshly
# written file for a moment, and os.replace then fails with PermissionError.
REPLACE_RETRIES = 5
REPLACE_RETRY_DELAY = 0.2


class InsufficientDiskSpaceError(OSError):
    """Raised before a write when the target drive has too little free space."""

    def __init__(self, message, path=None, free=None, needed=None):
        super().__init__(message)
        self.path = path
        self.free = free
        self.needed = needed


def _fmt_bytes(n):
    n = float(n)
    for unit in ('bytes', 'KB', 'MB', 'GB', 'TB'):
        if n < 1024 or unit == 'TB':
            return f'{n:.0f} {unit}' if unit == 'bytes' else f'{n:.1f} {unit}'
        n /= 1024
    return f'{n:.1f} TB'


def _drive_label(path: Path):
    anchor = path.anchor or str(path)
    return anchor.rstrip('\\/') or anchor


def ensure_free_space(path, needed_bytes, what):
    """Raise InsufficientDiskSpaceError when the drive holding *path* has less
    than *needed_bytes* free. *what* names the operation for the message.

    If the free space cannot be measured the check is skipped with a debug log:
    the write itself will then report the real error.
    """
    p = Path(path)
    probe = p
    while not probe.exists() and probe.parent != probe:
        probe = probe.parent
    try:
        free = shutil.disk_usage(probe).free
    except OSError:
        logger.debug('Free-space check skipped for %s', probe, exc_info=True)
        return
    needed = int(needed_bytes)
    if free < needed:
        drive = _drive_label(p.resolve() if p.exists() else probe.resolve())
        message = (f'Not enough free space on {drive} to {what}: '
                   f'{_fmt_bytes(free)} free, about {_fmt_bytes(needed)} needed. '
                   f'Free up {_fmt_bytes(needed - free)} and try again.')
        raise InsufficientDiskSpaceError(message, path=str(p), free=free, needed=needed)


def fsync_file(path):
    """Flush *path* to disk. Failures are logged, not raised."""
    fd = None
    try:
        fd = os.open(path, os.O_RDWR)
        os.fsync(fd)
    except OSError:
        logger.warning('Could not flush %s to disk', path, exc_info=True)
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                logger.debug('Could not close %s after fsync', path, exc_info=True)


def replace_with_retry(src, dst, retries=REPLACE_RETRIES, delay=REPLACE_RETRY_DELAY):
    """os.replace(src, dst), retried on PermissionError (file briefly held by
    another process on Windows). On final failure the error is re-raised and
    *dst* is untouched, because os.replace either succeeds or does nothing."""
    for attempt in range(retries):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if attempt == retries - 1:
                raise
            logger.info('Replace %s -> %s blocked (attempt %d of %d), retrying',
                        src, dst, attempt + 1, retries)
            time.sleep(delay)


def atomic_write_text(path, text, encoding='utf-8', newline=None):
    """Write *text* to *path* atomically (temp file in the same folder, fsync,
    os.replace). On failure the previous file is left as it was."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=f'.{path.name}.', suffix='.tmp', dir=path.parent)
    try:
        with os.fdopen(fd, 'w', encoding=encoding, newline=newline) as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        replace_with_retry(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            logger.debug('Could not remove temp file %s', tmp, exc_info=True)
        raise


@contextlib.contextmanager
def atomic_path(path):
    """Yield a sibling temp path (same suffix, so writers can pick the format from it) to write to; on a clean exit it is swapped
    onto *path* with os.replace, on an error it is removed and the old file is left whole."""
    path = Path(path)
    fd, tmp = tempfile.mkstemp(prefix=f'.{path.stem}.part-', suffix=path.suffix, dir=path.parent)
    os.close(fd)
    try:
        yield tmp
        replace_with_retry(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            logger.debug('Could not remove temp file %s', tmp, exc_info=True)
        raise


def set_aside_corrupt(path):
    """Move an unreadable file to <name>.corrupt so it is kept for inspection
    and the next save does not overwrite it. Returns the new path or None."""
    path = Path(path)
    target = path.with_name(path.name + '.corrupt')
    try:
        replace_with_retry(path, target)
        return target
    except OSError:
        logger.warning('Could not set aside unreadable file %s', path, exc_info=True)
        return None


class _LegacySettingsLoader(yaml.SafeLoader):
    """SafeLoader that also accepts python/* tags written by an older
    yaml.dump. It never imports or calls anything: a python/tuple becomes a
    list, any other python/* tag becomes its plain scalar, list or dict."""


def _construct_legacy_python_tag(loader, tag_suffix, node):
    if isinstance(node, yaml.SequenceNode):
        return loader.construct_sequence(node, deep=True)
    if isinstance(node, yaml.MappingNode):
        return loader.construct_mapping(node, deep=True)
    return loader.construct_scalar(node)


_LegacySettingsLoader.add_multi_constructor('tag:yaml.org,2002:python/', _construct_legacy_python_tag)


def safe_load_yaml_text(text, source=''):
    """yaml.safe_load, with a safe fallback for legacy python/* tags."""
    try:
        return yaml.safe_load(text)
    except yaml.constructor.ConstructorError:
        logger.info('%s has legacy python tags; reading them as plain values', source or 'settings')
        return yaml.load(text, Loader=_LegacySettingsLoader)  # nosec: SafeLoader subclass, no object construction


def load_yaml_settings(path):
    """Read a settings yaml file. Returns the dict, or None when the file is
    unreadable or does not hold a mapping; in that case a warning is logged
    and the file is moved aside as <name>.corrupt so defaults can be used."""
    path = Path(path)
    try:
        data = safe_load_yaml_text(path.read_text(encoding='utf-8'), str(path))
    except (yaml.YAMLError, UnicodeDecodeError, ValueError) as e:
        logger.warning('Settings file %s cannot be read (%s); using defaults', path, e, exc_info=True)
        set_aside_corrupt(path)
        return None
    if not isinstance(data, dict):
        logger.warning('Settings file %s does not hold settings (%s); using defaults',
                       path, type(data).__name__)
        set_aside_corrupt(path)
        return None
    return data


def dump_yaml_settings(path, settings):
    """Write a settings dict atomically. Plain types go through safe_dump; a
    value safe_dump cannot represent falls back to yaml.dump (old behaviour)
    with a warning, and load_yaml_settings still reads it without executing."""
    try:
        text = yaml.safe_dump(settings)
    except yaml.representer.RepresenterError:
        logger.warning('Settings for %s hold a non-plain value; writing it with tags', path, exc_info=True)
        text = yaml.dump(settings)
    atomic_write_text(path, text)

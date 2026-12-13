"""Non-destructive runtime edits for an existing OpenFOAM ``controlDict``.

The case dictionaries are user-owned in Run Solver Only mode.  PyFoam is
excellent for reading them, but serialising a ParsedParameterFile rewrites the
whole document and discards formatting/comments.  This module therefore makes
small, atomic, top-level entry replacements while preserving every unrelated
byte of a text dictionary.
"""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


_IDENTIFIER = re.compile(r"[A-Za-z_][A-Za-z0-9_<>.:+\-/]*")


@dataclass(frozen=True)
class _Entry:
    key: str
    value_start: int
    value_end: int


def _top_level_entries(text: str) -> dict[str, _Entry]:
    """Locate simple top-level ``key value;`` entries with a small lexer."""
    entries: dict[str, _Entry] = {}
    i, n, depth = 0, len(text), 0
    state = "code"
    while i < n:
        c = text[i]
        nxt = text[i + 1] if i + 1 < n else ""
        if state == "line":
            if c in "\r\n":
                state = "code"
            i += 1
            continue
        if state == "block":
            if c == "*" and nxt == "/":
                state, i = "code", i + 2
            else:
                i += 1
            continue
        if state in ("single", "double"):
            quote = "'" if state == "single" else '"'
            if c == "\\":
                i += 2
            elif c == quote:
                state, i = "code", i + 1
            else:
                i += 1
            continue
        if c == "/" and nxt == "/":
            state, i = "line", i + 2
            continue
        if c == "/" and nxt == "*":
            state, i = "block", i + 2
            continue
        if c == '"':
            state, i = "double", i + 1
            continue
        if c == "'":
            state, i = "single", i + 1
            continue
        if c in "{([":
            depth += 1
            i += 1
            continue
        if c in "})]":
            depth = max(0, depth - 1)
            i += 1
            continue
        if depth != 0 or not (c.isalpha() or c == "_"):
            i += 1
            continue
        match = _IDENTIFIER.match(text, i)
        if not match:
            i += 1
            continue
        key = match.group(0)
        cursor = match.end()
        while cursor < n and text[cursor].isspace():
            cursor += 1
        value_start = cursor
        # FF-0907: only a ``{`` sub-dictionary ends at its closing brace; a ``(`` / ``[`` list value
        # (``libs ("a.so");``, ``nu [0 2 -1 0 0 0 0] 1e-05;``) runs on to its ``;``.
        block_value = cursor < n and text[cursor] == "{"
        local_depth = 0
        local_state = "code"
        while cursor < n:
            ch = text[cursor]
            nx = text[cursor + 1] if cursor + 1 < n else ""
            if local_state == "line":
                if ch in "\r\n": local_state = "code"
            elif local_state == "block":
                if ch == "*" and nx == "/":
                    local_state, cursor = "code", cursor + 1
            elif local_state in ("single", "double"):
                quote = "'" if local_state == "single" else '"'
                if ch == "\\": cursor += 1
                elif ch == quote: local_state = "code"
            elif ch == "/" and nx == "/":
                local_state, cursor = "line", cursor + 1
            elif ch == "/" and nx == "*":
                local_state, cursor = "block", cursor + 1
            elif ch == '"': local_state = "double"
            elif ch == "'": local_state = "single"
            elif ch in "{([": local_depth += 1
            elif ch in "})]":
                local_depth = max(0, local_depth - 1)
                # OpenFOAM dictionary blocks (notably ``FoamFile { ... }``)
                # have no trailing semicolon.  Stop at the matching close so
                # the first simple entry that follows is lexed independently.
                if block_value and local_depth == 0:
                    entries[key] = _Entry(key, value_start, cursor + 1)
                    cursor += 1
                    break
            elif ch == ";" and local_depth == 0:
                entries[key] = _Entry(key, value_start, cursor)
                cursor += 1
                break
            cursor += 1
        i = max(cursor, match.end())
    return entries


def patch_control_dict(path: Path, updates: Mapping[str, object]) -> tuple[str, ...]:
    """Atomically patch top-level entries and return the keys actually changed."""
    path = Path(path)
    raw = path.read_bytes()
    text = raw.decode("utf-8")
    newline = "\r\n" if "\r\n" in text else "\n"
    entries = _top_level_entries(text)
    replacements: list[tuple[int, int, str, str]] = []
    additions: list[tuple[str, str]] = []
    changed: list[str] = []
    for key, value in updates.items():
        rendered = str(value)
        entry = entries.get(key)
        if entry is None:
            additions.append((key, rendered))
            changed.append(key)
            continue
        old = text[entry.value_start:entry.value_end]
        if old.strip() != rendered:
            leading = old[:len(old) - len(old.lstrip())]
            trailing = old[len(old.rstrip()):]
            replacements.append((entry.value_start, entry.value_end,
                                 f"{leading}{rendered}{trailing}", key))
            changed.append(key)
    for start, end, replacement, _ in sorted(replacements, reverse=True):
        text = text[:start] + replacement + text[end:]
    if additions:
        if text and not text.endswith(("\n", "\r")):
            text += newline
        width = max(16, max(len(key) + 4 for key, _ in additions))
        text += "".join(f"{key:<{width}}{value};{newline}" for key, value in additions)
    if not changed:
        return ()
    data = text.encode("utf-8")
    fd, temp_name = tempfile.mkstemp(prefix=f".{path.name}.", suffix=".tmp", dir=path.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp_name, path)
    except Exception:
        try: os.unlink(temp_name)
        except OSError: pass
        raise
    return tuple(changed)


# ---------------------------------------------------------------------------
# FA-A64-5: a failed put-back of temporary controlDict entries is recorded
# ---------------------------------------------------------------------------
# The validation run and a stopped remesh run write temporary endTime / stopAt /
# writeControl entries and put the case's own values back afterwards.  When the
# put-back fails, OpenFOAM 13 would read the shortened values as written on the
# next Run, so the failure is recorded beside the case, with a digest of the
# controlDict it left behind.  Once controlDict changes (regenerated or edited)
# the record is stale and dropped.
RESTORE_MARKER = '.foamflow_controlDict_restore_failed.json'


def _control_digest(case_dir) -> str:
    import hashlib
    path = Path(case_dir) / 'system' / 'controlDict'
    try:
        return hashlib.sha256(path.read_bytes()).hexdigest()
    except OSError:
        return ''


def mark_restore_failed(case_dir, source: str, error) -> None:
    """Record that ``source`` could not put controlDict back (never raises)."""
    import json
    try:
        record = {'source': str(source), 'error': str(error)[:300], 'digest': _control_digest(case_dir)}
        (Path(case_dir) / RESTORE_MARKER).write_text(json.dumps(record), encoding='utf-8')
    except Exception:   # noqa: BLE001 - DFX-A7: never raises (callers sit in except blocks)
        # The caller logged the restore failure; without the marker the next Run is not held back.
        import logging
        logging.getLogger(__name__).error('%s: the controlDict restore marker could not be written '
                                          'in %s; the next Run is not blocked', source, case_dir,
                                          exc_info=True)


def restore_failure_message(case_dir):
    """The reason the next plain Run must not start, or None (a stale record is removed)."""
    import json
    marker = Path(case_dir) / RESTORE_MARKER
    if not marker.is_file():
        return None
    try:
        record = json.loads(marker.read_text(encoding='utf-8'))
    except Exception:   # noqa: BLE001
        record = {}
    if record.get('digest') and record.get('digest') != _control_digest(case_dir):
        try:
            marker.unlink()
        except OSError:
            pass
        return None
    return ('system/controlDict still holds the temporary endTime / stopAt / writeControl entries of '
            f"{record.get('source') or 'an earlier run'}: putting the case's values back failed "
            f"({record.get('error') or 'unknown error'}). Regenerate the case (Generate & Run) or correct "
            'system/controlDict, then run again.')

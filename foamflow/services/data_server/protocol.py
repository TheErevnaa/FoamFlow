# -*- coding: utf-8 -*-
"""Pipe framing of the data server (README "Pipe protocol"): 4-byte little-endian length + pickled dict.

Standard library only: imported by the server's entry module and by the window's client.
"""
from __future__ import annotations

import pickle
import struct

_HEADER = struct.Struct('<I')

# request kinds (window -> server)
HELLO = 'hello'
OPEN = 'open'
READ_TIME = 'read_time'
MESH = 'mesh'
BOUNDARY = 'boundary'
ESTIMATE = 'estimate'
RELEASE = 'release'
ACK = 'ack'
STATUS = 'status'
SHUTDOWN = 'shutdown'
#: test only: the server process dies at once (crash and restart test)
CRASH = 'crash'
#: test only: the server sleeps holding the GIL-free pipe (a long read stand-in)
SLEEP = 'sleep'
#: volume_ops request on a held volume (foamflow/volume_ops/serving.py)
VOLUME = 'volume'
#: stop waiting for request ``target``; an op running it stops at its next checkpoint
SOFT_CANCEL = 'soft_cancel'

# answer kinds (server -> window)
RESULT = 'result'
PLAN = 'plan'
DATASET = 'dataset'
ERROR = 'error'
#: progress of a running volume op: ``fraction``, ``text``, ``phase`` ('volume')
PROGRESS = 'progress'

# error types
TIME_UNAVAILABLE = 'TimeUnavailable'
TIME_MISMATCH = 'TimeMismatch'
MEMORY_REFUSED = 'MemoryRefused'
UNSUPPORTED = 'Unsupported'
READ_ERROR = 'ReadError'
CANCELLED = 'Cancelled'
SUPERSEDED = 'Superseded'

#: modules the server must never import (import-chain guard)
FORBIDDEN_PREFIXES = ('PySide6', 'shiboken6', 'qasync', 'foamflow.main', 'foamflow.app',
                      'foamflow.view')


def encode(message: dict) -> bytes:
    body = pickle.dumps(message, protocol=pickle.HIGHEST_PROTOCOL)
    return _HEADER.pack(len(body)) + body


def write(stream, message: dict) -> None:
    stream.write(encode(message))
    stream.flush()


def _readExactly(stream, size: int):
    chunks = []
    left = size
    while left > 0:
        chunk = stream.read(left)
        if not chunk:
            return None
        chunks.append(chunk)
        left -= len(chunk)
    return b''.join(chunks)


def read(stream):
    """The next message, or None at end of file (the other side is gone)."""
    header = _readExactly(stream, _HEADER.size)
    if header is None:
        return None
    (size,) = _HEADER.unpack(header)
    body = _readExactly(stream, size)
    if body is None:
        return None
    return pickle.loads(body)


def forbiddenModules(modules) -> list:
    return sorted(name for name in modules
                  if any(name == p or name.startswith(p + '.') for p in FORBIDDEN_PREFIXES))

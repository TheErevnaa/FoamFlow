# -*- coding: utf-8 -*-
"""Which programs may drive this window over its local API.

The pairing token in the discovery file proves only that a program runs as
this user on this PC: any such program can read it. So the pairing token buys
the handshake and nothing else. The window hands out a single-use challenge;
the client signs it with an Ed25519 private key whose public half the window
trusts, and only then receives the session token every other route needs.

The signed message is the context string, a newline, then the challenge::

    foamflow-local-api-handshake-v1\\n<challenge>

Trusted public keys come from two places:

* ``TRUSTED_CLIENT_KEYS`` below -- the keys a build of this application
  trusts. Since 1.1.2 it holds the Erevnaa.AI key (``erevnaa-foamflow-2026-11``);
  before that it shipped EMPTY. Whoever builds the application adds the public key
  of each trusted local client there (key id -> raw 32-byte Ed25519 public
  key, base64). With the list empty and no per-launch key, no handshake can
  succeed and every route but ``/v1/health`` is refused: that is the safe
  default.
* a per-launch key (``--api-trust-pipe``): the program that launched the
  window hands one public key over a private pipe. In that mode the window
  trusts that key only (id ``LAUNCH_KEY_ID``), for that run only.

Sessions live in memory: they end when the API stops (and so when the window
exits), on ``drop_all()`` (the status light's "disconnect clients"), and after
``idle_timeout`` seconds without a request. A new launch needs a new handshake.

Failed answers are rate limited: after ``max_failures`` failed answers within
``failure_window`` seconds the handshake refuses every answer for
``cooldown`` seconds.

``cryptography`` is imported only when an answer is checked, or a key is
loaded. Nothing secret is logged.
"""
from __future__ import annotations

import base64
import binascii
import hmac
import secrets
import threading
import time
from typing import Callable, Optional

#: The text a client signs is this, a newline, then the challenge.
CONTEXT = b'foamflow-local-api-handshake-v1'
ALGORITHM = 'Ed25519'

# ---------------------------------------------------------------------------
# THE TRUSTED CLIENT KEYS OF THIS BUILD.
#
# Key id -> raw 32-byte Ed25519 public key, base64 (44 characters).
# Shipped empty until 1.1.2; now the Erevnaa.AI key only. To let a trusted local client drive your build of
# this application, add its PUBLIC key here, for example:
#
#     TRUSTED_CLIENT_KEYS = {
#         'my-client-2026-11': '<base64 of the 32-byte public key>',
#     }
#
# Never put a private key in this file or anywhere in this repository.
# Rotation: add the new key under a new id, release, move the client to it,
# remove the old id in the next release.
# ---------------------------------------------------------------------------
TRUSTED_CLIENT_KEYS: dict = {
    # Erevnaa.AI, which shows FoamFlow in a tab of its project and drives it through its FoamFlow MCP server
    # (hosted-window handover, 2026-12-18). Private half: %USERPROFILE%/.erevnaa/keys/foamflow-client-ed25519.pem
    'erevnaa-foamflow-2026-11': 'ZO/+JkvB3fXWqSYKPld5YVQ47O0vpeXAA7nwSLM1tj0=',
}

#: The key id of the per-launch key handed over ``--api-trust-pipe``.
LAUNCH_KEY_ID = 'launch'

CHALLENGE_SECONDS = 60.0
IDLE_TIMEOUT_SECONDS = 1800.0
MAX_OPEN_CHALLENGES = 32
MAX_SESSIONS = 32
MAX_FAILURES = 5
FAILURE_WINDOW_SECONDS = 60.0
COOLDOWN_SECONDS = 30.0


def signed_message(challenge: str) -> bytes:
    """What the client signs for ``challenge``."""
    return CONTEXT + b'\n' + str(challenge).encode('ascii')


def _eq(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode('utf-8'), b.encode('utf-8'))


def public_key_bytes(value: str) -> bytes:
    """The 32 raw bytes of a base64 public key; ValueError when it is not one."""
    try:
        raw = base64.b64decode(str(value).strip(), validate=True)
    except (binascii.Error, ValueError):
        raise ValueError('not base64') from None
    if len(raw) != 32:
        raise ValueError('an Ed25519 public key is 32 bytes')
    return raw


class ClientTrust:
    """Challenges handed out, the keys that may answer them, and the sessions won.

    Thread-safe: the routes run on the server thread, the status light reads
    the counts on the GUI thread.
    """

    def __init__(self, keys: Optional[dict] = None, *, clock: Callable[[], float] = time.monotonic,
                 challenge_seconds: float = CHALLENGE_SECONDS, idle_timeout: float = IDLE_TIMEOUT_SECONDS,
                 max_failures: int = MAX_FAILURES, failure_window: float = FAILURE_WINDOW_SECONDS,
                 cooldown: float = COOLDOWN_SECONDS):
        self.keys = {str(k): str(v) for k, v in (keys or {}).items()}
        for value in self.keys.values():
            public_key_bytes(value)                      # refuse a malformed key at once
        self.clock = clock
        self.challenge_seconds = float(challenge_seconds)
        self.idle_timeout = float(idle_timeout)
        self.max_failures = int(max_failures)
        self.failure_window = float(failure_window)
        self.cooldown = float(cooldown)
        self._lock = threading.Lock()
        self._challenges: dict = {}                      # challenge -> expiry
        self._sessions: dict = {}                        # session token -> last use
        self._failures: list = []                        # times of failed answers
        self._blocked_until = 0.0
        self.counts = {'handshakes': 0, 'failed': 0, 'rate_limited': 0}

    # ------------------------------------------------------------------ makers
    @classmethod
    def shipped(cls, **kw) -> 'ClientTrust':
        """The keys this build trusts (``TRUSTED_CLIENT_KEYS``)."""
        return cls(dict(TRUSTED_CLIENT_KEYS), **kw)

    @classmethod
    def per_launch(cls, public_key: str, **kw) -> 'ClientTrust':
        """Only the key the launching program handed over (``--api-trust-pipe``)."""
        return cls({LAUNCH_KEY_ID: public_key}, **kw)

    # ------------------------------------------------------------------ the handshake
    def challenge(self) -> dict:
        now = self.clock()
        with self._lock:
            self._challenges = {c: t for c, t in self._challenges.items() if t > now}
            while len(self._challenges) >= MAX_OPEN_CHALLENGES:
                self._challenges.pop(next(iter(self._challenges)))      # the oldest goes
            value = secrets.token_urlsafe(32)
            self._challenges[value] = now + self.challenge_seconds
        return {'challenge': value, 'expires_in': self.challenge_seconds, 'key_ids': sorted(self.keys),
                'algorithm': ALGORITHM, 'signs': CONTEXT.decode('ascii') + '\\n<challenge>'}

    def blocked_for(self) -> float:
        """Seconds until a failed-answer cool-down ends (0 when none runs)."""
        return max(0.0, self._blocked_until - self.clock())

    def _spend(self, challenge: str) -> Optional[float]:
        """Take ``challenge`` out (constant-time search); its expiry, or None."""
        found = None
        for held in list(self._challenges):
            if _eq(held, challenge):
                found = held
        if found is None:
            return None
        return self._challenges.pop(found)

    def _failed(self, now: float) -> None:
        self.counts['failed'] += 1
        self._failures = [t for t in self._failures if t > now - self.failure_window] + [now]
        if len(self._failures) >= self.max_failures:
            self._blocked_until = now + self.cooldown
            self._failures = []

    def answer(self, challenge, key_id, signature) -> tuple:
        """``(session_token, None)`` when ``signature`` is a trusted key's
        signature of a live challenge; ``(None, reason)`` otherwise.

        Reasons: ``rate_limited``, ``bad_request``, ``unknown_challenge``
        (expired, spent or never issued), ``unknown_key``, ``bad_signature``.
        A challenge is spent by its first answer, right or wrong.
        """
        now = self.clock()
        with self._lock:
            if now < self._blocked_until:
                self.counts['rate_limited'] += 1
                return None, 'rate_limited'
            if not all(isinstance(v, str) and v for v in (challenge, key_id, signature)):
                self._failed(now)
                return None, 'bad_request'
            expires = self._spend(challenge)
            if expires is None or expires <= now:
                self._failed(now)
                return None, 'unknown_challenge'
            public = None
            for held_id, value in self.keys.items():
                if _eq(held_id, key_id):
                    public = value
            if public is None:
                self._failed(now)
                return None, 'unknown_key'
            if not verify(public, signature, signed_message(challenge)):
                self._failed(now)
                return None, 'bad_signature'
            while len(self._sessions) >= MAX_SESSIONS:
                oldest = min(self._sessions, key=self._sessions.get)
                self._sessions.pop(oldest)
            session = secrets.token_urlsafe(32)
            self._sessions[session] = now
            self.counts['handshakes'] += 1
            return session, None

    # ------------------------------------------------------------------ sessions
    def _expire(self, now: float) -> None:
        if self.idle_timeout > 0:
            self._sessions = {s: t for s, t in self._sessions.items() if now - t < self.idle_timeout}

    def session_valid(self, session: Optional[str], *, touch: bool = True) -> bool:
        """``session`` is a live session token (constant-time compare); a valid
        one counts as activity for the idle timeout unless ``touch`` is False."""
        if not session or not isinstance(session, str):
            return False
        now = self.clock()
        with self._lock:
            self._expire(now)
            found = None
            for held in self._sessions:
                if _eq(held, session):
                    found = held
            if found is None:
                return False
            if touch:
                self._sessions[found] = now
            return True

    def end_session(self, session: str) -> bool:
        with self._lock:
            for held in list(self._sessions):
                if _eq(held, session):
                    self._sessions.pop(held)
                    return True
        return False

    def drop_all(self) -> int:
        """End every session and spend every challenge; returns how many sessions ended."""
        with self._lock:
            count = len(self._sessions)
            self._sessions.clear()
            self._challenges.clear()
        return count

    def session_count(self) -> int:
        with self._lock:
            self._expire(self.clock())
            return len(self._sessions)


def verify(public_key: str, signature: str, message: bytes) -> bool:
    """Ed25519 check of ``signature`` (base64) over ``message``. Never raises."""
    try:
        from cryptography.exceptions import InvalidSignature
        from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey
    except ImportError:
        return False
    try:
        key = Ed25519PublicKey.from_public_bytes(public_key_bytes(public_key))
        key.verify(base64.b64decode(signature, validate=True), message)
    except (InvalidSignature, ValueError, TypeError, binascii.Error):
        return False
    return True


__all__ = ['CONTEXT', 'ALGORITHM', 'TRUSTED_CLIENT_KEYS', 'LAUNCH_KEY_ID', 'ClientTrust', 'signed_message',
           'verify', 'public_key_bytes', 'CHALLENGE_SECONDS', 'IDLE_TIMEOUT_SECONDS']
